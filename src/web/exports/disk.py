"""Загрузка подготовленного файла на Диск. Не публикует ссылки и не отправляет письма."""
import json
import re
import socket
import ssl
import certifi
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler


class DeliveryError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DiskService:
    API = "https://cloud-api.yandex.net/v1/disk"

    def __init__(self, token, folder, shared_disk_id=""):
        self.shared_disk_id = shared_disk_id.strip()
        if not token or ".." in folder.split("/") or "\\" in folder:
            raise DeliveryError("Укажите токен Диска и корректный путь к папке")
        if self.shared_disk_id:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", self.shared_disk_id):
                raise DeliveryError("Проверьте идентификатор общего диска")
            self.folder = folder.strip("/")
        else:
            if not folder.startswith("disk:/") or not folder.strip("/"):
                raise DeliveryError("Для личного Диска укажите папку вида disk:/ИСУП Монитор")
            self.folder = folder.rstrip("/")
        self.token = token
        # Сохраняем системные сертификаты и дополняем их набором корневых CA из certifi.
        # Это позволяет проверять HTTPS и при отсутствии cert.pem у Python на macOS.
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=certifi.where())
        self.opener = build_opener(NoRedirect(), HTTPSHandler(context=context))

    def request(self, method, url, *, data=None, authorized=True):
        headers = {"Accept": "application/json"}
        if authorized:
            headers["Authorization"] = f"OAuth {self.token}"
        else:
            headers["Content-Type"] = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        try:
            with self.opener.open(Request(url, method=method, data=data, headers=headers), timeout=90) as response:
                return response.status, response.read()
        except HTTPError as error:
            # Токен, временный URL и тело серверной ошибки в журнал не попадают.
            raise DeliveryError(f"Яндекс Диск вернул HTTP {error.code}") from None
        except URLError as error:
            # Показываем тип сетевой ошибки, но не печатаем временный URL загрузки.
            host = urlsplit(url).hostname or "сервер Яндекс Диска"
            if isinstance(error.reason, socket.gaierror):
                message = f"не удалось разрешить DNS-имя {host}"
            elif isinstance(error.reason, ssl.SSLCertVerificationError):
                message = f"не удалось проверить сертификат {host}; проверьте сертификаты VPN или прокси"
            elif isinstance(error.reason, (TimeoutError, socket.timeout)):
                message = f"истекло время ожидания ответа от {host}"
            else:
                message = f"не удалось подключиться к {host} ({type(error.reason).__name__})"
            raise DeliveryError(f"Яндекс Диск недоступен: {message}") from None
        except (TimeoutError, socket.timeout):
            host = urlsplit(url).hostname or "сервер Яндекс Диска"
            raise DeliveryError(f"Яндекс Диск недоступен: истекло время ожидания ответа от {host}") from None

    def upload(self, path):
        """Папку создаёт администратор заранее; каждый снимок получает отдельный файл."""
        if self.shared_disk_id:
            # Общий диск адресуется составным путём vd:<метка>:disk:/<папка>.
            inner_path = "/".join(part for part in (self.folder, path.name) if part)
            destination = f"vd:{self.shared_disk_id}:disk:/{inner_path}"
            endpoint = f"{self.API}/virtual-disks/resources/upload"
        else:
            destination = f"{self.folder}/{path.name}"
            endpoint = f"{self.API}/resources/upload"
        # Файлы версионируются по имени, поэтому перезапись отключена.
        query = urlencode({"path": destination, "overwrite": "false"})
        _, body = self.request("GET", f"{endpoint}?{query}")
        try:
            payload = json.loads(body)
            href = payload["href"]
            parsed = urlsplit(href)
            if (payload.get("method") != "PUT" or parsed.scheme != "https" or parsed.username
                    or parsed.password or not parsed.hostname or not parsed.hostname.endswith(".yandex.net")):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise DeliveryError("Яндекс Диск вернул неизвестный адрес загрузки") from None
        status, _ = self.request("PUT", href, data=path.read_bytes(), authorized=False)
        if status not in {200, 201, 202}:
            raise DeliveryError("Загрузка на Диск не подтверждена")
        return "Принято Диском" if status == 202 else "Загружено"
