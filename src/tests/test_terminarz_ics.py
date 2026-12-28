"""Testy `terminarz.ics`: budowniczy pliku iCalendar (RFC 5545) bez I/O.

Siedem rzeczy, po jednej na test:

1. **Wzorzec bajt w bajt** (`golden/terminy_syntetyczne.ics`): ten sam
   zestaw wydarzeń i jawny moment wytworzenia dają zawsze te same
   bajty. Wzorzec obejmuje przecinek, średnik i nową linię w opisie
   oraz opis dłuższy niż 75 oktetów z polskimi literami, złamany w
   miejscu, w którym cięcie bajtowe rozcięłoby literę.
2. **Reguły RFC 5545 sprawdzane na tekście**, niezależnie od
   budowniczego: CRLF bez gołego LF, bloki `VCALENDAR`, `VTIMEZONE`,
   `VEVENT` i `VALARM` z wymaganych polami, limit 75 oktetów na linię.
3. **Escaping** wartości: przecinek, średnik i nowa linia w `SUMMARY`.
4. **Stabilność `UID`**: ten sam termin (ta sama data ustawowa i ten
   sam opis) daje ten sam identyfikator niezależnie od daty efektywnej;
   inny opis daje inny identyfikator.
5. **Determinizm i kolejność**: kolejność na wejściu nie zmienia bajtów
   wyjścia, wydarzenia idą po dacie.
6. **Pusta lista** to poprawny kalendarz z samą strefą czasową.
7. **Odmowa** dla `wytworzone` bez strefy: `DTSTAMP` w UTC nie ma z
   czego powstać.

Dane są fikcyjne.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, date, datetime

import pytest

from eliczydlo.terminarz import ics
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.terminarz.model import Termin
from tests.conftest import REPO_ROOT

_GOLDEN = REPO_ROOT / "src" / "tests" / "golden" / "terminy_syntetyczne.ics"

_WYTWORZONE = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)

#: Opis drugiego wydarzenia ma dokładnie 66 oktetów po `SUMMARY:`, a
#: zaraz potem dwubajtowe „Ż”: cięcie linii na 75 oktetach w połowie
#: znaku (zamiast na granicy znaku) rozcięłoby właśnie tę literę.
_OPIS_DLUGI = (
    "Zaliczka PIT-36L za poprzedni miesiąc (2026-09) - Żółć gęślą jaźń, "
    "żeby sprawdzić łamanie długiej linii"
)

_WYDARZENIA = (
    ics.Wydarzenie(
        uid="termin-2026-09-20-9f8e7d6c5b4a3921@eliczydlo.pl",
        data=date(2026, 9, 21),
        opis="ZUS DRA i składka zdrowotna za poprzedni miesiąc",
        opis_szczegolowy=(
            "Data ustawowa 2026-09-20; termin przypadał w dzień wolny i przesunął się "
            "na najbliższy dzień roboczy 2026-09-21.\n"
            "Termin liczy program eLiczydło ze Skrzynki pracy."
        ),
    ),
    ics.Wydarzenie(
        uid="termin-2026-09-25-0d3f5a7b9c1e2f34@eliczydlo.pl",
        data=date(2026, 9, 25),
        opis=(
            "JPK_V7, wpłata VAT; za poprzedni miesiąc\n"
            "dotyczy okresu, w którym firma jest czynnym podatnikiem VAT"
        ),
        opis_szczegolowy=(
            "Termin liczy program eLiczydło ze Skrzynki pracy.\n"
            "Dotyczy tylko okresu, w którym firma jest czynnym podatnikiem VAT; "
            "sprawdź, czy to ten miesiąc."
        ),
    ),
    ics.Wydarzenie(
        uid="termin-2026-10-20-1a2b3c4d5e6f7089@eliczydlo.pl",
        data=date(2026, 10, 20),
        opis=_OPIS_DLUGI,
        opis_szczegolowy="Termin liczy program eLiczydło ze Skrzynki pracy.",
    ),
)


def _linie(bajty: bytes) -> list[str]:
    return bajty.decode("utf-8").split("\r\n")


def _rozwin(linie: list[str]) -> list[str]:
    """Łączy linie kontynuacji (spacja na początku) z poprzednią, tak
    jak czytelnik .ics przed odczytem właściwości."""
    wynik: list[str] = []
    for linia in linie:
        if linia.startswith((" ", "\t")):
            wynik[-1] += linia[1:]
        else:
            wynik.append(linia)
    return wynik


def _bloki(linie: list[str], nazwa: str) -> list[list[str]]:
    """Treść każdego bloku `BEGIN:<nazwa>` ... `END:<nazwa>` (bez linii
    BEGIN/END), włącznie z blokami zagnieżdżonymi."""
    bloki: list[list[str]] = []
    glebokosc = 0
    for linia in linie:
        if linia == f"BEGIN:{nazwa}":
            glebokosc += 1
            if glebokosc == 1:
                bloki.append([])
                continue
        elif linia == f"END:{nazwa}":
            glebokosc -= 1
            if glebokosc == 0:
                continue
        if glebokosc > 0:
            bloki[-1].append(linia)
    return bloki


def test_zlote_bajty_pliku_dla_synthetycznych_wydarzen() -> None:
    """Ten sam zestaw i jawny `wytworzone` dają wzorzec bajt w bajt."""
    bajty = ics.buduj(_WYDARZENIA, wytworzone=_WYTWORZONE)
    assert bajty == _GOLDEN.read_bytes()


def test_reguly_rfc_5545_na_tekscie_pliku() -> None:
    """Reguły RFC czytane z TEKSTU, nie z budowniczego."""
    bajty = ics.buduj(_WYDARZENIA, wytworzone=_WYTWORZONE)
    linie = _linie(bajty)

    # Każdy koniec linii to CRLF: nie ma gołego LF ani gołego CR.
    assert bajty.count(b"\r\n") == bajty.count(b"\n") == bajty.count(b"\r")
    assert linie[0] == "BEGIN:VCALENDAR"
    assert linie[-1] == "" and linie[-2] == "END:VCALENDAR"

    # Limit 75 oktetów na linię (bez CRLF) i żadna linia nie zaczyna
    # się od dwukropka: linia kontynuacji zaczyna się spacją.
    for linia in linie:
        assert len(linia.encode("utf-8")) <= 75, linia
        assert not linia.startswith(":"), linia

    rozwiniete = _rozwin(linie)
    assert "VERSION:2.0" in rozwiniete
    assert any(l.startswith("PRODID:") for l in rozwiniete)
    assert "CALSCALE:GREGORIAN" in rozwiniete
    assert "METHOD:PUBLISH" in rozwiniete

    strefy = _bloki(rozwiniete, "VTIMEZONE")
    assert len(strefy) == 1
    assert "TZID:Europe/Warsaw" in strefy[0]
    standard = _bloki(strefy[0], "STANDARD")
    letni = _bloki(strefy[0], "DAYLIGHT")
    assert len(standard) == 1 and len(letni) == 1
    assert "TZOFFSETTO:+0100" in standard[0]
    assert "TZOFFSETTO:+0200" in letni[0]
    assert any(l.startswith("RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU") for l in standard[0])
    assert any(l.startswith("RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU") for l in letni[0])

    wydarzenia = _bloki(rozwiniete, "VEVENT")
    assert len(wydarzenia) == 3
    for wydarzenie in wydarzenia:
        assert any(l.startswith("UID:") for l in wydarzenie), wydarzenie
        assert any(re.fullmatch(r"DTSTAMP:\d{8}T\d{6}Z", l) for l in wydarzenie), wydarzenie
        assert any(
            re.fullmatch(r"DTSTART;TZID=Europe/Warsaw:\d{8}T090000", l) for l in wydarzenie
        ), wydarzenie
        assert any(
            re.fullmatch(r"DTEND;TZID=Europe/Warsaw:\d{8}T100000", l) for l in wydarzenie
        ), wydarzenie
        assert any(l.startswith("SUMMARY:") for l in wydarzenie), wydarzenie
        alarmy = _bloki(wydarzenie, "VALARM")
        assert len(alarmy) == 1, wydarzenie
        assert "TRIGGER:-P1D" in alarmy[0]
        assert "ACTION:DISPLAY" in alarmy[0]


def test_escaping_przecinka_srednika_i_nowej_linii_w_summaries() -> None:
    """Przecinek i średnik są zacyfikowane ukośnikiem, nowa linia to
    literał `\\n`; w pliku nie ma gołego znaku nowej linii w wartości."""
    linie = _rozwin(_linie(ics.buduj(_WYDARZENIA, wytworzone=_WYTWORZONE)))
    opisy = [l for l in linie if l.startswith("SUMMARY:")]
    assert (
        "SUMMARY:JPK_V7\\, wpłata VAT\\; za poprzedni miesiąc\\n"
        "dotyczy okresu\\, w którym firma jest czynnym podatnikiem VAT"
    ) in opisy
    assert not any("\n" in l for l in linie)


def test_uid_zalezy_od_daty_ustawowej_i_opisu_nie_od_efektywnej() -> None:
    termin = Termin(
        data=date(2026, 9, 21),
        opis="ZUS DRA i składka zdrowotna za poprzedni miesiąc",
        data_ustawowa=date(2026, 9, 20),
    )
    ten_sam = Termin(
        data=date(2026, 9, 21),
        opis="ZUS DRA i składka zdrowotna za poprzedni miesiąc",
        data_ustawowa=date(2026, 9, 20),
    )
    przesuniety = Termin(
        data=date(2026, 9, 20),
        opis="ZUS DRA i składka zdrowotna za poprzedni miesiąc",
        data_ustawowa=date(2026, 9, 20),
    )
    inny_opis = Termin(
        data=date(2026, 9, 21),
        opis="Zaliczka PIT-36L za poprzedni miesiąc",
        data_ustawowa=date(2026, 9, 20),
    )
    uid = ics.uid_dla(termin)
    assert uid == ics.uid_dla(ten_sam)
    assert uid == ics.uid_dla(przesuniety), "data efektywna nie może wchodzić do UID"
    assert uid != ics.uid_dla(inny_opis)
    skrot = hashlib.sha256(termin.opis.encode("utf-8")).hexdigest()[:16]
    assert uid == f"termin-2026-09-20-{skrot}@eliczydlo.pl"
    assert uid.endswith("@eliczydlo.pl")


def test_cudzyslow_przy_nazwie_okresu_nie_zmienia_uid() -> None:
    """Wersja 0.2.0 pisała nazwę okresu bez cudzysłowu. Ponowny import ma zaktualizować tamten wpis, a nie dodać drugi."""
    dzien = date(2027, 3, 31)
    dawny = "CIT-8 za okres obrotowy Rok obrotowy 2026"
    nowy = Termin(data=dzien, opis="CIT-8 za okres obrotowy „Rok obrotowy 2026”", data_ustawowa=dzien)
    skrot = hashlib.sha256(dawny.encode("utf-8")).hexdigest()[:16]
    assert ics.uid_dla(nowy) == f"termin-2027-03-31-{skrot}@eliczydlo.pl"


def test_dopisek_po_nowej_linii_nie_zmienia_uid() -> None:
    """Termin z dopiskiem po znaku nowej linii (np. „Zeznanie złożone”) i ten sam termin bez dopisku to jeden wpis w kalendarzu.
    UID liczy się z pierwszej linii opisu. Dziś skrót idzie z całego opisu, więc dopisek zmienia UID i ponowny eksport
    dubluje termin."""
    dzien = date(2027, 3, 31)
    goly = Termin(data=dzien, opis="CIT-8 za 2026", data_ustawowa=dzien)
    z_dopiskiem = Termin(data=dzien, opis="CIT-8 za 2026\nZeznanie złożone", data_ustawowa=dzien)
    skrot = hashlib.sha256("CIT-8 za 2026".encode("utf-8")).hexdigest()[:16]
    assert ics.uid_dla(goly) == f"termin-2027-03-31-{skrot}@eliczydlo.pl"
    assert ics.uid_dla(z_dopiskiem) == ics.uid_dla(goly)


def test_uid_terminu_jpk_z_uwaga_i_bez_niej_jest_ten_sam() -> None:
    """JPK_PKPiR za rok mieszany dostaje uwagę w opisie. Wpis w kalendarzu ma zostać ten sam, więc UID nie zależy od uwagi.
    Termin ma datę ustawową 30.04.2027."""
    data_goly, opis_goly = terminarz_model.termin_jpk_kpir(2026)
    data_uwaga, opis_uwaga = terminarz_model.termin_jpk_kpir(
        2026, "Od roku 2027 JPK_V7M dla pozostałych podatników"
    )
    assert data_goly == data_uwaga == date(2027, 4, 30)
    assert opis_uwaga != opis_goly
    assert ics.uid_dla(Termin(data=data_uwaga, opis=opis_uwaga, data_ustawowa=data_uwaga)) == ics.uid_dla(
        Termin(data=data_goly, opis=opis_goly, data_ustawowa=data_goly)
    )


def test_ten_sam_zestaw_w_innej_kolejnosci_daje_te_same_bajty() -> None:
    pierwszy = ics.buduj(_WYDARZENIA, wytworzone=_WYTWORZONE)
    assert pierwszy == ics.buduj(_WYDARZENIA, wytworzone=_WYTWORZONE)
    odwrotnie = ics.buduj(tuple(reversed(_WYDARZENIA)), wytworzone=_WYTWORZONE)
    assert odwrotnie == pierwszy
    linie = _rozwin(_linie(pierwszy))
    daty = [l for l in linie if l.startswith("DTSTART;")]
    assert daty == [
        "DTSTART;TZID=Europe/Warsaw:20260921T090000",
        "DTSTART;TZID=Europe/Warsaw:20260925T090000",
        "DTSTART;TZID=Europe/Warsaw:20261020T090000",
    ]


def test_pusta_lista_to_poprawny_kalendarz_bez_wydarzen() -> None:
    bajty = ics.buduj((), wytworzone=_WYTWORZONE)
    linie = _linie(bajty)
    assert b"VEVENT" not in bajty
    assert linie[0] == "BEGIN:VCALENDAR" and linie[-2] == "END:VCALENDAR"
    assert "BEGIN:VTIMEZONE" in linie and "TZID:Europe/Warsaw" in linie
    assert "END:VTIMEZONE" in linie


def test_buduj_odmawia_daty_bez_strefy() -> None:
    """`DTSTAMP` w UTC wymaga momentu ze strefą: data naiwna to odmowa,
    nie zgadywanie, którą strefę miał na myśli wołający."""
    with pytest.raises(ValueError, match="strefą"):
        ics.buduj(_WYDARZENIA, wytworzone=datetime(2026, 12, 6, 8, 0))
