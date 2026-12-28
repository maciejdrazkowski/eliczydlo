"""Testy `uslugi.import_historii` na prawdziwej bazie (migracja 0055):
podgląd niczego nie zapisuje, zatwierdzenie zostawia wiersze, kopie plików
i dziennik, duplikat (ten sam plik) jest pomijany, konflikt numeru z
innym NIPem odmawia zatwierdzenia (decyzja D4/D5 w WYNIK toru).

Pliki FA(3) buduje `faktura_xml` z `test_import_historii_fa3` — te same
dokumenty schemat-pliki co testy parsera.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi.import_historii import (
    FRAZA_POTWIERDZENIA,
    KATALOG_KOPII,
    zatwierdz_faktury_fa3,
    podglad_faktur_fa3,
    wiersze_importu,
)
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_import_historii_fa3 import _przetworzony, faktura_xml, faktura_z_ratami_xml

_NABYWCA_INNY = "2222222222"


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def srodowisko(tmp_path: Path):
    cfg = _cfg(tmp_path)
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _partia(*pary: tuple[str, bytes]) -> list[tuple[str, bytes]]:
    return list(pary)


def test_podglad_niczego_nie_zapisuje(srodowisko, tmp_path):
    cfg, conn = srodowisko
    pliki = _partia(("a.xml", faktura_xml("FV/2025/1")), ("b.xml", faktura_xml("FV/2025/2")))

    podglad = podglad_faktur_fa3(cfg, conn, pliki)

    assert [(w.numer, w.stan) for w in podglad.wiersze] == [
        ("FV/2025/1", "nowa"),
        ("FV/2025/2", "nowa"),
    ]
    assert podglad.liczba_nowych == 2
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == 0
    assert not (cfg.katalog_zalacznikow / KATALOG_KOPII).exists()


def test_zatwierdzenie_zostawia_wiersze_kopie_i_dziennik(srodowisko):
    cfg, conn = srodowisko
    pliki = _partia(("a.xml", faktura_xml("FV/2025/1")), ("b.xml", faktura_xml("FV/2025/2")))

    wynik = zatwierdz_faktury_fa3(cfg, conn, pliki, kontekst=kontekst_testowy())

    assert [w.numer for w in wynik.importowane] == ["FV/2025/1", "FV/2025/2"]
    assert wynik.pominiete_duplikaty == ()
    wiersze = wiersze_importu(conn)
    assert [w.numer for w in wiersze] == ["FV/2025/1", "FV/2025/2"]
    assert wiersze[0].rok == 2025
    assert wiersze[0].netto == Decimal("1200.00")
    assert wiersze[0].vat == Decimal("246.00")
    assert wiersze[0].brutto == Decimal("1446.00")
    for wiersz in wiersze:
        kopia = Path(wiersz.sciezka_xml)
        assert kopia.is_file(), kopia
        assert kopia.parent == cfg.katalog_zalacznikow / KATALOG_KOPII
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'import_historii_faktury'").fetchone()[0] == 2


def test_duplikat_po_numerze_i_nipie_jest_pomijany(srodowisko):
    cfg, conn = srodowisko
    plik = faktura_xml("FV/2025/1")
    zatwierdz_faktury_fa3(cfg, conn, _partia(("a.xml", plik)), kontekst=kontekst_testowy())

    drugi_raz = zatwierdz_faktury_fa3(cfg, conn, _partia(("a.xml", plik)), kontekst=kontekst_testowy())

    assert drugi_raz.importowane == ()
    assert drugi_raz.pominiete_duplikaty == ("FV/2025/1",)
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 1


def test_dwa_eksporty_tej_samej_faktury_w_partii_drugi_jest_duplikatem(srodowisko):
    """Dwa pliki tej samej faktury (różne nazwy, te same bajty) w jednej partii: pierwszy wchodzi,
    drugi jest duplikatem z tej partii. Gdyby podgląd nie uwzględniał partii, oba dostałyby stan
    „nowa" i zatwierdzenie padłoby na UNIQUE (numer, nabywca_nip, data_wystawienia)."""
    cfg, conn = srodowisko
    xml = faktura_xml("FV/2025/1")
    partia = _partia(("a.xml", xml), ("a (1).xml", xml))

    podglad = podglad_faktur_fa3(cfg, conn, partia)
    assert [w.stan for w in podglad.wiersze] == ["nowa", "duplikat"]

    wynik = zatwierdz_faktury_fa3(cfg, conn, partia, kontekst=kontekst_testowy())

    assert [w.numer for w in wynik.importowane] == ["FV/2025/1"]
    assert wynik.pominiete_duplikaty == ("FV/2025/1",)
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 1


def test_w_partii_ten_sam_numer_data_i_nabywca_z_inna_trescia_odmawia_calosci(srodowisko):
    """Ten sam numer, data i nabywca w jednej partii, ale inna treść pliku: to nie duplikat, tylko
    konflikt. Podgląd oznacza drugi plik jako odmowę i zatwierdzenie nie zapisuje nic."""
    cfg, conn = srodowisko
    partia = _partia(
        ("a.xml", faktura_xml("FV/2025/1")),
        ("a (1).xml", faktura_xml("FV/2025/1", termin_platnosci=None)),
    )

    podglad = podglad_faktur_fa3(cfg, conn, partia)
    assert [w.stan for w in podglad.wiersze] == ["nowa", "odmowa"]

    with pytest.raises(NieprawidloweDaneError, match="nieczytelne"):
        zatwierdz_faktury_fa3(cfg, conn, partia, kontekst=kontekst_testowy())
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 0


def test_faktura_bez_nip_nabywcy_idzie_do_rejestru_i_ma_swojego_duplikata(srodowisko):
    """BrakID (konsument albo firma z UE bez NIP) wchodzi do rejestru z pustym `nabywca_nip`
    i nie blokuje partii. Druga faktura o tym numerze bez NIP jest duplikatem: NULL w UNIQUE
    nie rozdzieli dwóch takich samych wierszy, więc strażą jest częściowy indeks
    `ux_faktura_import_bez_nip` (numer, identyfikator, nazwa, data wystawienia; migracja 0329)."""
    cfg, conn = srodowisko
    partia = _partia(
        ("a.xml", faktura_xml("FV/2025/1", nabywca_brak_id=True)),
        ("b.xml", faktura_xml("FV/2025/2")),
    )

    wynik = zatwierdz_faktury_fa3(cfg, conn, partia, kontekst=kontekst_testowy())

    assert [w.numer for w in wynik.importowane] == ["FV/2025/1", "FV/2025/2"]
    assert [(w.numer, w.nabywca_nip) for w in wiersze_importu(conn)] == [
        ("FV/2025/1", None),
        ("FV/2025/2", "1111111111"),
    ]

    drugi_raz = zatwierdz_faktury_fa3(
        cfg, conn, _partia(("c.xml", faktura_xml("FV/2025/1", nabywca_brak_id=True))), kontekst=kontekst_testowy()
    )

    assert drugi_raz.pominiete_duplikaty == ("FV/2025/1",)
    # Kopia wiersza bez NIP-u ma identyfikator, więc CHECK przechodzi i zatrzymuje ją dopiero
    # częściowy indeks ux_faktura_import_bez_nip.
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
        conn.execute(
            "INSERT INTO faktura_import (numer, nabywca_nip, nabywca_identyfikator, rok, data_wystawienia, "
            "sprzedawca_nip, nabywca_nazwa, netto, vat, brutto, sciezka_xml, plik_sha256) "
            "SELECT numer, nabywca_nip, nabywca_identyfikator, rok, data_wystawienia, sprzedawca_nip, "
            "nabywca_nazwa, netto, vat, brutto, sciezka_xml, plik_sha256 FROM faktura_import "
            "WHERE numer = 'FV/2025/1' AND nabywca_nip IS NULL"
        )
    assert conn.execute("SELECT count(*) FROM faktura_import WHERE numer = 'FV/2025/1'").fetchone()[0] == 1


def test_podglad_pokazuje_konflikt_numeru_jako_uwage_bez_odmowy(srodowisko):
    """Podgląd nie odmawia konfliktu numeru (to informacja dla człowieka,
    stąd „nowa" z uwagą); odmawia dopiero zatwierdzenie — test niżej."""
    cfg, conn = srodowisko
    zatwierdz_faktury_fa3(
        cfg, conn, _partia(("a.xml", faktura_xml("FV/2025/1"))), kontekst=kontekst_testowy()
    )

    podglad = podglad_faktur_fa3(
        cfg, conn, _partia(("b.xml", faktura_xml("FV/2025/1", nabywca_nip=_NABYWCA_INNY)))
    )

    assert podglad.wiersze[0].stan == "nowa"
    assert podglad.wiersze[0].powod is not None and "1111111111" in podglad.wiersze[0].powod


def test_konflikt_numeru_z_innym_nipem_odmawia_zatwierdzenia(srodowisko):
    cfg, conn = srodowisko
    zatwierdz_faktury_fa3(
        cfg, conn, _partia(("a.xml", faktura_xml("FV/2025/1"))), kontekst=kontekst_testowy()
    )

    with pytest.raises(NieprawidloweDaneError, match="innego nabywcy"):
        zatwierdz_faktury_fa3(
            cfg,
            conn,
            _partia(("b.xml", faktura_xml("FV/2025/1", nabywca_nip=_NABYWCA_INNY))),
            kontekst=kontekst_testowy(),
        )
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 1


def test_konflikt_numeru_wewnatrz_partii_odmawia(srodowisko):
    cfg, conn = srodowisko
    with pytest.raises(NieprawidloweDaneError, match="innego nabywcy"):
        zatwierdz_faktury_fa3(
            cfg,
            conn,
            _partia(
                ("a.xml", faktura_xml("FV/2025/1")),
                ("b.xml", faktura_xml("FV/2025/1", nabywca_nip=_NABYWCA_INNY)),
            ),
            kontekst=kontekst_testowy(),
        )
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 0


def test_plik_nieczytelny_odmawia_calego_zatwierdzenia(srodowisko):
    cfg, conn = srodowisko
    zepsuty = _przetworzony(faktura_xml("FV/2025/9"), "f:Fa/f:RodzajFaktury", "KOR")
    with pytest.raises(NieprawidloweDaneError, match="nieczytelne"):
        zatwierdz_faktury_fa3(
            cfg,
            conn,
            _partia(("dobry.xml", faktura_xml("FV/2025/3")), ("zly.xml", zepsuty)),
            kontekst=kontekst_testowy(),
        )
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == 0


def test_pusta_partia_odmawia(srodowisko):
    cfg, conn = srodowisko
    with pytest.raises(NieprawidloweDaneError, match="Nie wskazano żadnego pliku"):
        podglad_faktur_fa3(cfg, conn, [])


def test_powtorzona_nazwa_pliku_w_partii_odmawia(srodowisko):
    cfg, conn = srodowisko
    ten_sam = faktura_xml("FV/2025/1")
    with pytest.raises(NieprawidloweDaneError, match="tej samej nazwie"):
        podglad_faktur_fa3(cfg, conn, _partia(("a.xml", ten_sam), ("a.xml", ten_sam)))


def test_wiersze_importu_zaweza_rok(srodowisko):
    cfg, conn = srodowisko
    zatwierdz_faktury_fa3(
        cfg,
        conn,
        _partia(
            ("a.xml", faktura_xml("FV/2024/1", data_wystawienia=date(2024, 11, 5))),
            ("b.xml", faktura_xml("FV/2025/1")),
        ),
        kontekst=kontekst_testowy(),
    )

    wszystkie = wiersze_importu(conn)
    assert [w.numer for w in wszystkie] == ["FV/2024/1", "FV/2025/1"]
    assert [w.numer for w in wiersze_importu(conn, 2025)] == ["FV/2025/1"]
    assert [w.numer for w in wiersze_importu(conn, 2024)] == ["FV/2024/1"]


def test_fraza_potwierdzenia_jest_wspolna_dla_strony():
    """Strona porównuje wpisany napis przez `ekrany.sprawdz_potwierdzenie`,
    więc fraza musi być jedna dla strony, okna i testów — zmiana tu bez
    strony zostawiałaby użytkownika z formularzem, który zawsze odmawia."""
    assert FRAZA_POTWIERDZENIA == "IMPORT"


def test_ta_sama_faktura_z_inna_data_to_osobny_wiersz(srodowisko):
    """Numeracja zaczyna się co roku od nowa: "1/03" w marcu 2024 i w marcu 2025 dla tego samego
    nabywcy to dwie faktury. Kwoty ręcznie: 1000,00 + 200,00 netto, 230,00 + 16,00 VAT, 1446,00 brutto."""
    cfg, conn = srodowisko
    partia = _partia(
        ("2024.xml", faktura_xml("1/03", data_wystawienia=date(2024, 3, 5))),
        ("2025.xml", faktura_xml("1/03", data_wystawienia=date(2025, 3, 7))),
    )

    wynik = zatwierdz_faktury_fa3(cfg, conn, partia, kontekst=kontekst_testowy())

    assert wynik.pominiete_duplikaty == ()
    wiersze = wiersze_importu(conn)
    assert [(w.numer, w.data_wystawienia) for w in wiersze] == [
        ("1/03", date(2024, 3, 5)),
        ("1/03", date(2025, 3, 7)),
    ]
    assert [w.brutto for w in wiersze] == [Decimal("1446.00"), Decimal("1446.00")]


def test_numer_u_innego_nabywcy_w_innym_roku_nie_jest_konfliktem(srodowisko):
    """Numeracja zaczyna się co rok od nowa, więc "1/03" dla nabywcy A z marca 2024 i "1/03" dla
    nabywcy B z marca 2025 w jednej partii to dwie różne faktury. Podgląd nie daje uwagi o numerze,
    a zatwierdzenie wpisuje obie. Kod sprzed poprawki: zatwierdzenie odmawia z `konflikt_numeru`,
    a podgląd dostaje uwagę o nabywcy A na drugim wierszu."""
    cfg, conn = srodowisko
    partia = _partia(
        ("a.xml", faktura_xml("1/03", data_wystawienia=date(2024, 3, 5))),
        ("b.xml", faktura_xml("1/03", data_wystawienia=date(2025, 3, 7), nabywca_nip=_NABYWCA_INNY)),
    )

    podglad = podglad_faktur_fa3(cfg, conn, partia)
    assert [w.powod for w in podglad.wiersze] == [None, None]

    wynik = zatwierdz_faktury_fa3(cfg, conn, partia, kontekst=kontekst_testowy())

    assert len(wynik.importowane) == 2
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 2


def test_ten_sam_numer_data_i_nabywca_z_inna_trescia_odmawia(srodowisko):
    cfg, conn = srodowisko
    zatwierdz_faktury_fa3(
        cfg, conn, _partia(("a.xml", faktura_xml("FV/2025/1"))), kontekst=kontekst_testowy()
    )
    inna_tresc = faktura_xml("FV/2025/1", termin_platnosci=None)

    podglad = podglad_faktur_fa3(cfg, conn, _partia(("b.xml", inna_tresc)))

    assert podglad.wiersze[0].stan == "odmowa"
    with pytest.raises(NieprawidloweDaneError, match="nieczytelne"):
        zatwierdz_faktury_fa3(cfg, conn, _partia(("b.xml", inna_tresc)), kontekst=kontekst_testowy())
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 1


def test_nazwa_kopii_nie_zawiera_znakow_spoza_bezpiecznego_zbioru(srodowisko):
    """Numer z obcego pliku nie wychodzi poza katalog kopii i nie daje nazwy, której system nie zapisze:
    znaki spoza [A-Za-z0-9._-] (dwukropek, kreska pionowa, ukośniki) zamieniają się na `_`."""
    cfg, conn = srodowisko
    xml = faktura_xml("FS:1|2025\\..\\x")

    wynik = zatwierdz_faktury_fa3(cfg, conn, _partia(("a.xml", xml)), kontekst=kontekst_testowy())

    kopia = Path(wynik.importowane[0].sciezka_xml)
    assert kopia.name == f"FS_1_2025_.._x-{hashlib.sha256(xml).hexdigest()[:8]}.xml"
    assert kopia.parent == cfg.katalog_zalacznikow / KATALOG_KOPII
    assert kopia.is_file()


def test_bardzo_dlugi_numer_nie_przekracza_nazwy_pliku(srodowisko):
    """Numer ma do 256 znaków, a nazwa pliku do 255 bajtów: nazwa kopii przycina numer do 80 znaków."""
    cfg, conn = srodowisko
    xml = faktura_xml("A" * 250)

    wynik = zatwierdz_faktury_fa3(cfg, conn, _partia(("a.xml", xml)), kontekst=kontekst_testowy())

    kopia = Path(wynik.importowane[0].sciezka_xml)
    assert kopia.name == f"{'A' * 80}-{hashlib.sha256(xml).hexdigest()[:8]}.xml"
    assert kopia.is_file()


def test_zatwierdzenie_z_innymi_plikami_niz_w_podgladzie_odmawia(srodowisko):
    cfg, conn = srodowisko
    podgladany = faktura_xml("FV/2025/1")
    podglad = podglad_faktur_fa3(cfg, conn, _partia(("a.xml", podgladany)))

    with pytest.raises(NieprawidloweDaneError, match="nie są tymi"):
        zatwierdz_faktury_fa3(
            cfg,
            conn,
            _partia(("b.xml", faktura_xml("FV/2025/2"))),
            kontekst=kontekst_testowy(),
            oczekiwane_sha256=podglad.skroty_sha256,
        )
    assert conn.execute("SELECT count(*) FROM faktura_import").fetchone()[0] == 0

    wynik = zatwierdz_faktury_fa3(
        cfg,
        conn,
        _partia(("a.xml", podgladany)),
        kontekst=kontekst_testowy(),
        oczekiwane_sha256=podglad.skroty_sha256,
    )
    assert [w.numer for w in wynik.importowane] == ["FV/2025/1"]


def test_raty_wchodza_w_calosci_z_uwaga_w_podgladzie_i_bez_terminu(srodowisko):
    """Faktura na raty nie kończy partii odmową: podgląd pokazuje ją jako nową z uwagą o ratach, a zatwierdzenie
    zapisuje ją z pustym terminem płatności. Kwoty jak w `faktura_xml`: 1200.00 netto, 1446.00 brutto."""
    cfg, conn = srodowisko
    partia = _partia(("r.xml", faktura_z_ratami_xml("FV/2025/9")))

    podglad = podglad_faktur_fa3(cfg, conn, partia)

    (wiersz,) = podglad.wiersze
    assert wiersz.stan == "nowa"
    assert wiersz.powod is not None and "raty:" in wiersz.powod
    assert podglad.liczba_odmow == 0

    wynik = zatwierdz_faktury_fa3(cfg, conn, partia, kontekst=kontekst_testowy())

    assert [w.numer for w in wynik.importowane] == ["FV/2025/9"]
    assert wynik.importowane[0].brutto == Decimal("1446.00")
    assert conn.execute("SELECT termin_platnosci FROM faktura_import WHERE numer = 'FV/2025/9'").fetchone() == (None,)
