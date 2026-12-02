"""jpk: JPK_V7M — generator (`jpk.v7m`), klient e-bramki (`jpk.bramka`),
uzgodnienie KPIR<->JPK (`jpk.uzgodnienie`) — zadania/4.3/4.4.
Czysty konsument `rejestr_vat`/`kpir`: czyta, nigdy nie
księguje ani nie zapisuje do cudzych tabel."""

from lxml import etree


def do_bajtow(root: etree._Element) -> bytes:
    """Serializuje JPK z deklaracją XML w cudzysłowach.

    lxml pisze `<?xml version='1.0' encoding='UTF-8'?>` (apostrofy), a Klient
    JPK_WEB Ministerstwa Finansów odrzuca taki plik komunikatem „ma błędny
    format”, choć XSD go przyjmuje (sprawdzone na JPK_V7M).
    """
    tresc = etree.tostring(root, encoding="UTF-8")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + tresc
