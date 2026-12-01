"""Excel из общего экспорта; одинаковые данные дают одинаковый файл и хеш."""
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from src.web.projects.export import build_workbook


for prefix, uri in (
    ("cp", "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"),
    ("dc", "http://purl.org/dc/elements/1.1/"),
    ("dcterms", "http://purl.org/dc/terms/"),
    ("xsi", "http://www.w3.org/2001/XMLSchema-instance"),
):
    ElementTree.register_namespace(prefix, uri)


def build_attachment(rows, exported_on):
    data = build_workbook(rows, show_contacts=False)
    output = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(output, "w", compression=ZIP_DEFLATED) as target:
        for name in sorted(source.namelist()):
            content = source.read(name)
            if name == "docProps/core.xml":
                root = ElementTree.fromstring(content)
                for field in ("created", "modified"):
                    element = root.find("{http://purl.org/dc/terms/}" + field)
                    if element is not None:
                        element.text = f"{exported_on.isoformat()}T00:00:00Z"
                content = ElementTree.tostring(root, encoding="utf-8")
            # Время упаковки не должно превращать точный повтор письма в новую отправку.
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            target.writestr(info, content)
    return output.getvalue()
