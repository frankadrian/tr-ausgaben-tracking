"""Alle bekannten Datei-Importer und automatische Formaterkennung."""

from finanz.importing.base import Importer, ImportFormatError
from finanz.importing.trade_republic_csv import TradeRepublicCsvImporter

# Phase 2: ING- und DKB-Importer hier ergänzen.
IMPORTERS: dict[str, Importer] = {
    "tr_csv": TradeRepublicCsvImporter(),
}


def detect_importer(data: bytes) -> tuple[str, Importer]:
    for key, importer in IMPORTERS.items():
        if importer.detect(data):
            return key, importer
    raise ImportFormatError(
        "Dateiformat nicht erkannt. Unterstützt: " + ", ".join(i.label for i in IMPORTERS.values())
    )
