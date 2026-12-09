"""Один запуск сбора МЕГАПОЛИС вручную или из планировщика."""
import asyncio
import json

from .service import MegapolisError, refresh_snapshot


def main():
    try:
        result = asyncio.run(refresh_snapshot())
    except MegapolisError as error:
        raise SystemExit(str(error)) from None
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
