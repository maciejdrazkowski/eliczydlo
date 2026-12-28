"""Reguły księgowania zakupu według NIP sprzedawcy (migracja 0061):
`kpir.reguly` liczy propozycje po N jednakowych decyzjach, `uslugi.kpir`
okleja decyzje użytkownika (zapis, usunięcie, odrzucenie propozycji)
kopertą `operacja`/`transakcja`/`dziennik`. Reguła podpowiada przy
księgowaniu i nigdy nie księguje sama."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from eliczydlo.bledy import KpirError, KonfiguracjaError, NieprawidloweDaneError, VatJpkError
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import reguly as kpir_reguly
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import plik_xml_zakupu

NIP_DOSTAWCY = "1112223344"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "kpir": {"prog_reguly_zakupu": 2},
        },
    )



def _wstaw_fakture_zakupu(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    sprzedawca_nip: str = NIP_DOSTAWCY,
    sprzedawca_nazwa: str = "Dostawca Testowy",
    netto: str = "1000.00",
) -> int:
    vat = (Decimal(netto) * Decimal("0.23")).quantize(Decimal("0.01"))
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, ?, '1122003017', '2026-08-05', '2026-08-05',
                  '2026-08-05', '2026-08-05', ?, ?, ?,
                  'PLN', 'zakup.xml', 'ok')
        """,
        (nr_ksef, f"FV/{nr_ksef}", sprzedawca_nip, sprzedawca_nazwa, netto, str(vat), str(Decimal(netto) + vat)),
    )
    # Zakup z KSeF dostaje realny plik XML: bez niego zasilanie odmawia odliczenia.
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{faktura_id}"), faktura_id),
    )
    conn.commit()
    return faktura_id


def _zaksieguj(
    conn: sqlite3.Connection,
    *,
    nr_ksef: str,
    nip: str = NIP_DOSTAWCY,
    kolumna: str = "15",
    odliczenie: str = "pelne",
    proporcja: Decimal | None = None,
    podstawa: str | None = None,
    srodek_trwaly: bool = False,
    netto: str = "1000.00",
) -> int:
    """Jedna decyzja księgowania: ta sama para funkcji co w
    `uslugi.kpir.zaksieguj_zakup_i_eksportuj`, bez eksportu (testy
    licznika nie czytają plików). Zwraca id faktury zakupu, a nie wynik księgowania."""
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef=nr_ksef, sprzedawca_nip=nip, netto=netto)
    with transakcja(conn):
        wpis_id = kpir_model.zaksieguj_fakture_zakupu(
            conn, faktura_id, miesiac="2026-08", kolumna_kosztu=kolumna
        ).wpis_id
        rv_model.zasilanie_zakup(
            conn,
            faktura_id,
            prawo_do_odliczenia=odliczenie,
            proporcja=proporcja,
            podstawa_czesciowego=podstawa,
            srodek_trwaly=srodek_trwaly,
        )
    assert wpis_id is not None
    return faktura_id


def _kod(blad: KpirError) -> str:
    assert blad.kod is not None
    return str(blad.kod)


# --- reguły użytkownika -----------------------------------------------------


def test_regula_zapisuje_sie_i_odczytuje_po_nip(conn):
    regula_id = kpir_reguly.wstaw_regule(
        conn,
        sprzedawca_nip="111-222 33 44",
        kolumna_kosztu="15",
        prawo_do_odliczenia="pelne",
    )
    reguly = kpir_reguly.reguly(conn)
    assert [r.regula_id for r in reguly] == [regula_id]
    assert reguly[0].sprzedawca_nip == NIP_DOSTAWCY  # spacje i myślnik znormalizowane
    assert reguly[0].proporcja is None
    assert reguly[0].srodek_trwaly is False
    podpowiedz = kpir_reguly.regula_dla(conn, NIP_DOSTAWCY)
    assert podpowiedz is not None
    assert podpowiedz.kolumna_kosztu == "15"
    assert kpir_reguly.regula_dla(conn, "9998887776") is None


def test_odmowy_walidacji_przed_zapisem(conn):
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn, sprzedawca_nip="12345", kolumna_kosztu="15", prawo_do_odliczenia="pelne"
        )
    assert _kod(blad.value) == "kpir.regula_zly_nip"
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="16", prawo_do_odliczenia="pelne"
        )
    assert _kod(blad.value) == "kpir.regula_kolumna"
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="15", prawo_do_odliczenia="polowne"
        )
    assert _kod(blad.value) == "kpir.regula_odliczenie"
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="15", prawo_do_odliczenia="czesciowe"
        )
    assert _kod(blad.value) == "kpir.regula_brak_proporcji"
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn,
            sprzedawca_nip=NIP_DOSTAWCY,
            kolumna_kosztu="15",
            prawo_do_odliczenia="czesciowe",
            proporcja=Decimal("1"),
        )
    assert _kod(blad.value) == "kpir.regula_proporcja"
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn,
            sprzedawca_nip=NIP_DOSTAWCY,
            kolumna_kosztu="15",
            prawo_do_odliczenia="pelne",
            proporcja=Decimal("0.5"),
        )
    assert _kod(blad.value) == "kpir.regula_proporcja_zbedna"
    assert kpir_reguly.reguly(conn) == ()


def test_druga_regula_dla_tego_nipu_jest_odmawiana(conn):
    kpir_reguly.wstaw_regule(
        conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="15", prawo_do_odliczenia="pelne"
    )
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="12", prawo_do_odliczenia="brak"
        )
    assert _kod(blad.value) == "kpir.regula_istnieje"


def test_regula_czesciowa_trzyma_proporcje_jako_ulamek_i_zrodlo(conn):
    kpir_reguly.wstaw_regule(
        conn,
        sprzedawca_nip=NIP_DOSTAWCY,
        kolumna_kosztu="14",
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.5"),
        podstawa_czesciowego="pojazd_86a",
        srodek_trwaly=True,
    )
    regula = kpir_reguly.regula_dla(conn, NIP_DOSTAWCY)
    assert regula is not None
    assert regula.proporcja == Decimal("0.5")
    assert regula.podstawa_czesciowego == "pojazd_86a"
    assert regula.srodek_trwaly is True


def test_usun_regule_i_odmowa_nieznanego_id(conn):
    regula_id = kpir_reguly.wstaw_regule(
        conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="13", prawo_do_odliczenia="brak"
    )
    kpir_reguly.usun_regule(conn, regula_id)
    assert kpir_reguly.reguly(conn) == ()
    with pytest.raises(KpirError) as blad:
        kpir_reguly.usun_regule(conn, regula_id)
    assert _kod(blad.value) == "kpir.regula_nieznana"


# --- licznik jednakowych decyzji --------------------------------------------


def test_bez_progu_propozycji_nie_ma_nigdy(conn):
    for numer in range(4):
        _zaksieguj(conn, nr_ksef=f"K{numer}")
    assert kpir_reguly.propozycje(conn, None) == ()


def test_propozycja_dopiero_po_osiagnieciu_progu(conn):
    _zaksieguj(conn, nr_ksef="K1")
    assert kpir_reguly.propozycje(conn, 2) == ()
    _zaksieguj(conn, nr_ksef="K2")
    propozycje = kpir_reguly.propozycje(conn, 2)
    assert len(propozycje) == 1
    p = propozycje[0]
    assert p.sprzedawca_nip == NIP_DOSTAWCY
    assert p.kolumna_kosztu == "15"
    assert p.prawo_do_odliczenia == "pelne"
    assert p.liczba_decyzji == 2


def test_rozne_decyzje_licza_sie_osobno(conn):
    _zaksieguj(conn, nr_ksef="K1")
    _zaksieguj(conn, nr_ksef="K2", kolumna="12")
    _zaksieguj(conn, nr_ksef="K3", odliczenie="brak")
    _zaksieguj(conn, nr_ksef="K4", srodek_trwaly=True)
    assert kpir_reguly.propozycje(conn, 2) == ()
    # Ta sama decyzja "15/pelne/brak proporcji/nie śr. trwały" dopiero się
    # powtarza — proporcja i środek trwały są treścią decyzji.
    _zaksieguj(conn, nr_ksef="K5")
    propozycje = kpir_reguly.propozycje(conn, 2)
    assert [p.sprzedawca_nip for p in propozycje] == [NIP_DOSTAWCY]
    assert propozycje[0].liczba_decyzji == 2


def test_propozycja_z_proporcja_porownuje_ulamki_nie_napisy(conn):
    # 0.5 i 0.50 to ta sama proporcja: decyzje liczą się razem.
    _zaksieguj(
        conn, nr_ksef="K1", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="pojazd_86a"
    )
    _zaksieguj(
        conn, nr_ksef="K2", odliczenie="czesciowe", proporcja=Decimal("0.50"), podstawa="pojazd_86a"
    )
    propozycje = kpir_reguly.propozycje(conn, 2)
    assert len(propozycje) == 1
    assert propozycje[0].proporcja == Decimal("0.5")


def test_regula_zapisana_zamyka_propozycje(conn):
    for numer in range(2):
        _zaksieguj(conn, nr_ksef=f"K{numer}")
    assert len(kpir_reguly.propozycje(conn, 2)) == 1
    kpir_reguly.wstaw_regule(
        conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="15", prawo_do_odliczenia="pelne"
    )
    assert kpir_reguly.propozycje(conn, 2) == ()


def test_odrzucona_propozycja_nie_wraca_az_do_zmiany_decyzji(conn):
    for numer in range(2):
        _zaksieguj(conn, nr_ksef=f"K{numer}")
    odrzucona = kpir_reguly.odrzuc(conn, NIP_DOSTAWCY, prog=2)
    assert odrzucona.liczba_decyzji == 2
    assert kpir_reguly.propozycje(conn, 2) == ()
    # Trzecia taka sama decyzja nie przywraca odrzuconej propozycji.
    _zaksieguj(conn, nr_ksef="K3")
    assert kpir_reguly.propozycje(conn, 2) == ()
    # Zmiana decyzji (inna kolumna) jest nową sytuacją i może wrócić.
    _zaksieguj(conn, nr_ksef="K4", kolumna="12")
    _zaksieguj(conn, nr_ksef="K5", kolumna="12")
    propozycje = kpir_reguly.propozycje(conn, 2)
    assert [p.kolumna_kosztu for p in propozycje] == ["12"]


def test_odrzucenie_bez_propozycji_jest_odmawiane(conn):
    _zaksieguj(conn, nr_ksef="K1")
    with pytest.raises(KpirError) as blad:
        kpir_reguly.odrzuc(conn, NIP_DOSTAWCY, prog=2)
    assert _kod(blad.value) == "kpir.propozycja_brak"


def test_zapisana_regula_kasuje_odrzucona_propozycje(conn):
    for numer in range(2):
        _zaksieguj(conn, nr_ksef=f"K{numer}")
    kpir_reguly.odrzuc(conn, NIP_DOSTAWCY, prog=2)
    # Właściciel zmienia zdanie: zapisuje regułę po wszystkich decyzjach.
    kpir_reguly.wstaw_regule(
        conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="15", prawo_do_odliczenia="pelne"
    )
    liczba = conn.execute("SELECT COUNT(*) FROM odrzucona_propozycja_reguly").fetchone()[0]
    assert liczba == 0


def test_regula_innej_decyzji_nie_odwoluje_odrzucenia(conn):
    # Właściciel odrzucił podpowiedź 15/pelne, a potem ręcznie zapisał
    # regułę 12/brak: świadome "nie" dla 15/pelne zostaje i ta propozycja
    # nie wraca po kolejnych księgowaniach tego sprzedawcy.
    for numer in range(2):
        _zaksieguj(conn, nr_ksef=f"K{numer}")
    kpir_reguly.odrzuc(conn, NIP_DOSTAWCY, prog=2)
    regula_id = kpir_reguly.wstaw_regule(
        conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="12", prawo_do_odliczenia="brak"
    )
    # R097#1: sama reguła 12/brak nie może skasować odrzucenia 15/pelne (jeden wiersz zostaje).
    odrzucone = conn.execute(
        "SELECT COUNT(*) FROM odrzucona_propozycja_reguly WHERE sprzedawca_nip = ?",
        (NIP_DOSTAWCY,),
    ).fetchone()[0]
    assert odrzucone == 1
    # Po usunięciu reguły 12/brak odrzucenie nadal blokuje propozycję 15/pelne (2 decyzje >= prog 2).
    kpir_reguly.usun_regule(conn, regula_id)
    assert kpir_reguly.propozycje(conn, 2) == ()
    _zaksieguj(conn, nr_ksef="K9")
    assert kpir_reguly.propozycje(conn, 2) == ()


# --- warstwa usług -----------------------------------------------------------


def test_podpowiedz_uslug_jest_czysta_i_wybacza_nip(conn):
    kpir_reguly.wstaw_regule(
        conn, sprzedawca_nip=NIP_DOSTAWCY, kolumna_kosztu="15", prawo_do_odliczenia="pelne"
    )
    regula = uslugi_kpir.podpowiedz_reguly_zakupu(conn, NIP_DOSTAWCY)
    assert regula is not None
    assert regula.kolumna_kosztu == "15"
    assert uslugi_kpir.podpowiedz_reguly_zakupu(conn, None) is None
    assert uslugi_kpir.podpowiedz_reguly_zakupu(conn, "IE1234567FA") is None


def test_dodaj_regule_zostawia_wpis_w_dzienniku(conn, cfg):
    regula_id = uslugi_kpir.dodaj_regule_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        sprzedawca_nip=NIP_DOSTAWCY,
        kolumna_kosztu="15",
        prawo_do_odliczenia="pelne",
    )
    wpisy = [
        w
        for w in dziennik.wpisy(conn, encja="regula_zakupu")
        if w["operacja"] == "regula_zakupu_dodana"
    ]
    assert [w["encja_id"] for w in wpisy] == [regula_id]


def test_usun_regule_zostawia_pelny_stan_w_dzienniku(conn, cfg):
    regula_id = uslugi_kpir.dodaj_regule_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        sprzedawca_nip=NIP_DOSTAWCY,
        kolumna_kosztu="15",
        prawo_do_odliczenia="pelne",
    )
    uslugi_kpir.usun_regule_zakupu(cfg, conn, regula_id, kontekst=kontekst_testowy())
    wpisy = [
        w
        for w in dziennik.wpisy(conn, encja="regula_zakupu")
        if w["operacja"] == "regula_zakupu_usunieta"
    ]
    assert len(wpisy) == 1
    przed = json.loads(wpisy[0]["dane_przed"])
    assert przed["sprzedawca_nip"] == NIP_DOSTAWCY
    assert przed["kolumna_kosztu"] == "15"


def test_odrzuc_propozycji_usluga_zostawia_slad(conn, cfg):
    for numer in range(2):
        _zaksieguj(conn, nr_ksef=f"K{numer}")
    uslugi_kpir.odrzuc_propozycje_reguly(cfg, conn, NIP_DOSTAWCY, kontekst=kontekst_testowy())
    wpisy = dziennik.wpisy(conn, encja="odrzucona_propozycja_reguly")
    assert len(wpisy) == 1
    assert wpisy[0]["operacja"] == "regula_zakupu_propozycja_odrzucona"


def test_zaksieguj_zakup_zwraca_propozycje_w_wyniku(conn, cfg):
    for numer in range(2):
        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg,
            conn,
            _wstaw_fakture_zakupu(conn, nr_ksef=f"K{numer}"),
            kontekst=kontekst_testowy(),
            miesiac="2026-08",
            kolumna_kosztu="15",
            odliczenie="pelne",
        )
    assert wynik.propozycja_reguly is not None
    assert wynik.propozycja_reguly.liczba_decyzji == 2
    assert wynik.propozycja_reguly.sprzedawca_nip == NIP_DOSTAWCY


def test_zaksieguj_zakup_bez_progu_w_configu_nie_proponuje(conn, tmp_path):
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )
    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        _wstaw_fakture_zakupu(conn, nr_ksef="K1"),
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie="pelne",
    )
    assert wynik.wpis_id is not None
    assert wynik.propozycja_reguly is None


@pytest.mark.parametrize(
    ("prog", "poczatek_tresci_odmowy"),
    [
        (
            "3",
            "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu ma być liczbą całkowitą bez cudzysłowu",
        ),
        (0, "Propozycje reguł są wyłączone, bo config.toml [kpir] prog_reguly_zakupu ma być liczbą dodatnią"),
    ],
)
def test_zaksieguj_zakup_z_blednym_progiem_zapisuje_i_mowi_o_configu(conn, cfg, prog, poczatek_tresci_odmowy):
    """Błędny próg w configu nie cofa księgowania: wpis KPiR i wiersz VAT powstają, wyniku nie zastępuje wyjątek,
    a treść odmowy wraca w informacji o księgowaniu. Propozycji nie ma, a lista propozycji po zapisie jest pusta."""
    cfg.dane_surowe["kpir"] = {"prog_reguly_zakupu": prog}
    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef="K-PROG")

    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg,
        conn,
        faktura_id,
        kontekst=kontekst_testowy(),
        miesiac="2026-08",
        kolumna_kosztu="15",
        odliczenie="pelne",
    )

    assert wynik.wpis_id is not None
    assert wynik.rejestr_vat_id is not None
    assert wynik.propozycja_reguly is None
    assert wynik.informacja is not None
    assert poczatek_tresci_odmowy in wynik.informacja
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0] == 1
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)
        ).fetchone()[0]
        == 1
    )
    assert uslugi_kpir.propozycje_regul_zakupu(cfg, conn) == ()


def test_jednakowe_decyzje_odmieniaja_liczbe_dla_okna_strony_i_cli():
    # Ta sama odmiana idzie do nagłówka okna, zdania na stronie, CLI i zdania propozycji. 2 i 22 wpadają w drugą klasę,
    # 12 i 14 w trzecią.
    assert [kpir_reguly.jednakowe_decyzje(n) for n in (1, 2, 4, 5, 12, 22)] == [
        "1 jednakowa decyzja",
        "2 jednakowe decyzje",
        "4 jednakowe decyzje",
        "5 jednakowych decyzji",
        "12 jednakowych decyzji",
        "22 jednakowe decyzje",
    ]


def test_prog_reguly_zakupu_odczyt_configu(tmp_path):
    dane = {"sciezki": {}}

    def konfiguracja(kpir: dict) -> Konfiguracja:
        return Konfiguracja(katalog_glowny=tmp_path, dane_surowe={**dane, "kpir": kpir})

    assert konfiguracja({"prog_reguly_zakupu": 3}).prog_reguly_zakupu == 3
    assert Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dict(dane)).prog_reguly_zakupu is None
    with pytest.raises(KonfiguracjaError):
        konfiguracja({"prog_reguly_zakupu": "3"}).prog_reguly_zakupu
    with pytest.raises(KonfiguracjaError):
        konfiguracja({"prog_reguly_zakupu": 0}).prog_reguly_zakupu


@pytest.mark.parametrize(
    ("prawo", "proporcja", "srodek", "podstawa", "oczekiwany"),
    [
        # Zdanie dla środka z VAT nieodliczonym mówi o progu, nie o jednym miejscu dla VAT.
        (
            "czesciowe",
            Decimal("0.5"),
            True,
            "pojazd_86a",
            "kolumna 13, odliczenie VAT: częściowe, proporcja 50,00%, "
            "źródło proporcji: pojazd, połowa VAT (art. 86a), "
            "środek trwały: tak; VAT nieodliczony idzie do kosztu KPiR, a gdy wartość "
            "początkowa przekracza 10000 zł, do wartości początkowej środka "
            "(art. 22d ust. 1, art. 22g ust. 3 ustawy o PIT)",
        ),
        # Reguła sprzed źródła: proporcja jest, źródła nie ma, więc tekst każe je wybrać.
        (
            "czesciowe",
            Decimal("0.5"),
            False,
            None,
            "kolumna 13, odliczenie VAT: częściowe, proporcja 50,00%, "
            "źródło proporcji: nie podano w regule, wybierz je przy księgowaniu, "
            "środek trwały: nie",
        ),
        (
            "brak",
            None,
            True,
            None,
            "kolumna 13, odliczenie VAT: brak prawa do odliczenia, "
            "środek trwały: tak; VAT nieodliczony idzie do kosztu KPiR, a gdy wartość "
            "początkowa przekracza 10000 zł, do wartości początkowej środka "
            "(art. 22d ust. 1, art. 22g ust. 3 ustawy o PIT)",
        ),
        # Przy pełnym odliczeniu nie ma VAT nieodliczonego do wpisania w wartość.
        (
            "pelne",
            None,
            True,
            None,
            "kolumna 13, odliczenie VAT: pełne, środek trwały: tak",
        ),
        (
            "brak",
            None,
            False,
            None,
            "kolumna 13, odliczenie VAT: brak prawa do odliczenia, środek trwały: nie",
        ),
    ],
)
def test_opis_decyzji_podstawa_vat_w_wartosci_poczatkowej(prawo, proporcja, srodek, podstawa, oczekiwany):
    assert kpir_reguly.opis_decyzji("13", prawo, proporcja, srodek, podstawa) == oczekiwany


# Jedna propozycja na NIP: odrzucenie wskazuje tylko NIP, więc druga propozycja tego samego
# sprzedawcy odrzuciłaby się w miejsce tej, którą właściciel widział.
# Ręcznie: prog 3; 10 decyzji 15/pełne i 3 decyzje 12/pełne. Przed poprawką były dwie propozycje.
def test_jedna_propozycja_na_nip_i_odrzucenie_zdejmuje_te_widoczna(conn):
    for numer in range(10):
        _zaksieguj(conn, nr_ksef=f"A{numer}")
    for numer in range(3):
        _zaksieguj(conn, nr_ksef=f"B{numer}", kolumna="12")
    propozycje = kpir_reguly.propozycje(conn, 3)
    assert [(p.kolumna_kosztu, p.liczba_decyzji) for p in propozycje] == [("15", 10)]
    kpir_reguly.odrzuc(conn, NIP_DOSTAWCY, prog=3)
    propozycje = kpir_reguly.propozycje(conn, 3)
    assert [(p.kolumna_kosztu, p.liczba_decyzji) for p in propozycje] == [("12", 3)]


# Remis najczęstszych decyzji to brak propozycji, a nie wybór jednej z nich.
# Ręcznie: 3 decyzje 15/pełne i 3 decyzje 12/pełne przy progu 3.
def test_remis_dwoch_decyzji_nie_daje_propozycji(conn):
    for numer in range(3):
        _zaksieguj(conn, nr_ksef=f"A{numer}")
        _zaksieguj(conn, nr_ksef=f"B{numer}", kolumna="12")
    assert kpir_reguly.propozycje(conn, 3) == ()


# Ręcznie: trzy zakupy jednego NIP, netto 100,00, 120,00 i 80,00, kolumna 15 i pełne odliczenie.
# Liczba decyzji 3, największa kwota netto w złotych 120,00, a wszystkie trzy to jedna decyzja.
def test_historia_sprzedawcow_liczy_decyzje_i_najwyzsza_kwote(conn):
    for numer, netto in (("H1", "100.00"), ("H2", "120.00"), ("H3", "80.00")):
        _zaksieguj(conn, nr_ksef=numer, netto=netto)
    historia = kpir_reguly.historia_sprzedawcow(conn)
    wpis = historia[NIP_DOSTAWCY]
    assert wpis.liczba == 3
    assert wpis.najwyzsza_kwota == Decimal("120.00")
    assert len(wpis.decyzje) == 1
    assert wpis.ostatnia in wpis.decyzje


def _drugi_wiersz_kpir(conn: sqlite3.Connection, faktura_id: int) -> None:
    """Drugi wiersz KPiR tej samej faktury, jaki dopisuje zwrot albo korekta RR: kopia wiersza z nowym `lp`."""
    kolumny = [r[1] for r in conn.execute("PRAGMA table_info(kpir_wpis)") if r[1] not in ("id", "lp")]
    lista = ", ".join(kolumny)
    conn.execute(
        f"INSERT INTO kpir_wpis (lp, {lista}) SELECT (SELECT MAX(lp) + 1 FROM kpir_wpis), {lista} "
        "FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
        (faktura_id,),
    )
    conn.commit()


def test_historia_pomija_korekte_w_ostatniej_i_najwyzszej_kwocie(conn):
    """Korekta KOR zaksięgowana po zwykłych zakupach, z inną kolumną i większą kwotą, nie zmienia ostatniej decyzji
    ani najwyższej kwoty, bo korekta nie jest osobną decyzją (jak w `ksiegi.reguly_konta`). Ręcznie: zakupy 100,00
    i 120,00 zł w kolumnie 15; korekta 500,00 zł w kolumnie 12, dopisana później i oznaczona jako KOR."""
    _zaksieguj(conn, nr_ksef="H1", netto="100.00")
    _zaksieguj(conn, nr_ksef="H2", netto="120.00")
    korekta = _zaksieguj(conn, nr_ksef="K1", netto="500.00", kolumna="12")
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'KOR' WHERE id = ?", (korekta,))
    conn.commit()

    wpis = kpir_reguly.historia_sprzedawcow(conn)[NIP_DOSTAWCY]

    assert wpis.liczba == 2
    assert wpis.najwyzsza_kwota == Decimal("120.00")
    assert wpis.decyzje == frozenset({("15", "pelne", None, False, None)})
    assert wpis.ostatnia == ("15", "pelne", None, False, None)


def test_historia_liczy_fakture_raz_przy_dwoch_wierszach_kpir(conn):
    """Faktura z dwoma wierszami KPiR to jedna faktura: liczba i najwyższa kwota nie rosną."""
    faktura = _zaksieguj(conn, nr_ksef="D1", netto="100.00")
    _drugi_wiersz_kpir(conn, faktura)

    wpis = kpir_reguly.historia_sprzedawcow(conn)[NIP_DOSTAWCY]

    assert wpis.liczba == 1
    assert wpis.najwyzsza_kwota == Decimal("100.00")


# --- źródło proporcji w regule i w decyzjach --------------------------------


def test_regula_czesciowa_bez_zrodla_odmawia_przed_zapisem(conn):
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn,
            sprzedawca_nip=NIP_DOSTAWCY,
            kolumna_kosztu="15",
            prawo_do_odliczenia="czesciowe",
            proporcja=Decimal("0.5"),
        )
    assert _kod(blad.value) == "kpir.regula_brak_podstawy"
    assert kpir_reguly.reguly(conn) == ()


def test_zrodlo_przy_innym_prawie_niz_czesciowe_odmawia(conn):
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn,
            sprzedawca_nip=NIP_DOSTAWCY,
            kolumna_kosztu="15",
            prawo_do_odliczenia="pelne",
            podstawa_czesciowego="art90",
        )
    assert _kod(blad.value) == "kpir.regula_podstawa_zbedna"
    assert kpir_reguly.reguly(conn) == ()


def test_nieznane_zrodlo_regula_odmawia(conn):
    with pytest.raises(KpirError) as blad:
        kpir_reguly.wstaw_regule(
            conn,
            sprzedawca_nip=NIP_DOSTAWCY,
            kolumna_kosztu="15",
            prawo_do_odliczenia="czesciowe",
            proporcja=Decimal("0.5"),
            podstawa_czesciowego="zgadywane",
        )
    assert _kod(blad.value) == "kpir.regula_podstawa"


def test_dodaj_regule_czesciowa_zapisuje_zrodlo_w_dzienniku(conn, cfg):
    uslugi_kpir.dodaj_regule_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        sprzedawca_nip=NIP_DOSTAWCY,
        kolumna_kosztu="15",
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.5"),
        podstawa_czesciowego="szacunek_ust8",
    )
    (regula,) = kpir_reguly.reguly(conn)
    assert regula.podstawa_czesciowego == "szacunek_ust8"
    (wpis,) = [
        w
        for w in dziennik.wpisy(conn, encja="regula_zakupu")
        if w["operacja"] == "regula_zakupu_dodana"
    ]
    assert json.loads(wpis["dane_po"])["podstawa_czesciowego"] == "szacunek_ust8"


def test_dwa_zrodla_przy_tej_samej_proporcji_licza_sie_osobno(conn):
    # Te same 0,5 z art. 90 i z pojazdu to dwie różne decyzje: osobne liczniki i osobne propozycje.
    for numer in range(2):
        _zaksieguj(
            conn, nr_ksef=f"A{numer}", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="art90"
        )
    _zaksieguj(
        conn, nr_ksef="P0", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="pojazd_86a"
    )
    propozycje = kpir_reguly.propozycje(conn, 2)
    assert [(p.podstawa_czesciowego, p.liczba_decyzji) for p in propozycje] == [("art90", 2)]
    assert "--podstawa-czesciowego art90" in kpir_reguly.zdanie_propozycji(propozycje[0])

    _zaksieguj(
        conn, nr_ksef="P1", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="pojazd_86a"
    )
    # Remis 2:2 między źródłami to brak propozycji: jedna propozycja na NIP, remis nie wybiera.
    # Dwie decyzje 0,5 nie sumują się do 4, bo liczniki są osobne, więc propozycji nadal nie ma.
    assert kpir_reguly.propozycje(conn, 2) == ()

    _zaksieguj(
        conn, nr_ksef="A2", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="art90"
    )
    propozycje = kpir_reguly.propozycje(conn, 2)
    assert [(p.podstawa_czesciowego, p.liczba_decyzji) for p in propozycje] == [("art90", 3)]


def test_odrzucenie_jednego_zrodla_nie_odrzuca_drugiego(conn):
    for numer in range(3):
        _zaksieguj(
            conn, nr_ksef=f"A{numer}", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="art90"
        )
    for numer in range(2):
        _zaksieguj(
            conn, nr_ksef=f"P{numer}", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="pojazd_86a"
        )
    # `odrzuc` bierze pierwszą propozycję NIP: przy 3 i 2 decyzjach to art. 90 (większa liczba).
    odrzucona = kpir_reguly.odrzuc(conn, NIP_DOSTAWCY, prog=2)
    assert odrzucona.podstawa_czesciowego == "art90"
    assert [p.podstawa_czesciowego for p in kpir_reguly.propozycje(conn, 2)] == ["pojazd_86a"]


def test_decyzja_czesciowa_bez_zrodla_nie_liczy_sie_do_propozycji(conn):
    # Wiersz sprzed migracji 0407 nie ma źródła: nie wiadomo, czym decyzja była, więc nie daje propozycji,
    # której nie da się zapisać.
    for numer in range(2):
        _zaksieguj(
            conn, nr_ksef=f"K{numer}", odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa="art90"
        )
    conn.execute("UPDATE rejestr_vat_zakup SET podstawa_czesciowego = NULL")
    assert kpir_reguly.propozycje(conn, 2) == ()


def test_regula_sprzed_zrodla_podpowiada_proporcje_i_wymaga_wyboru(conn, cfg):
    # Reguła bez kolumny źródła (zapisana przed migracją 0413): podpowiada proporcję, a źródło trzeba
    # wybrać przy księgowaniu. Bez wyboru księgowanie odmawia i nie zapisuje wpisu.
    conn.execute(
        "INSERT INTO regula_zakupu (sprzedawca_nip, kolumna_kosztu, prawo_do_odliczenia, "
        "proporcja_odliczenia, srodek_trwaly) VALUES (?, '15', 'czesciowe', '0.5', 0)",
        (NIP_DOSTAWCY,),
    )
    regula = uslugi_kpir.podpowiedz_reguly_zakupu(conn, NIP_DOSTAWCY)
    assert regula is not None
    assert regula.podstawa_czesciowego is None
    assert regula.proporcja == Decimal("0.5")
    assert "nie podano w regule" in kpir_reguly.opis_decyzji("15", "czesciowe", Decimal("0.5"), False, None)

    faktura_id = _wstaw_fakture_zakupu(conn, nr_ksef="K1")
    with pytest.raises(VatJpkError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg,
            conn,
            faktura_id,
            kontekst=kontekst_testowy(),
            miesiac="2026-08",
            kolumna_kosztu="15",
            odliczenie="czesciowe",
            proporcja=Decimal("0.5"),
        )
    assert blad.value.kod == "rejestr_vat.podstawa_brak"
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (faktura_id,)
    ).fetchone()[0] == 0


def test_zakup_z_reguly_pojazd_86a_bez_rodzaju_odmawia_tylko_te_jedna_fakture(conn, cfg):
    # Reguła niesie prawo „częściowe” z podstawą pojazd_86a, ale nie niesie rodzaju samochodu (rodzaj jest przy
    # samochodzie, nie przy sprzedawcy). Zakup z reguły bez rodzaju odmawia kodem z czytelnym komunikatem i nie
    # zostawia wpisu. Kolejny zakup z tej samej reguły, z rodzajem `bez_limitu`, się księguje: jedna odmowa nie
    # wywraca serii. Ręcznie: netto 1 000 zł, VAT 230 zł, połowa VAT odliczona, nieodliczona 115 zł: koszt 1 115 zł.
    kpir_reguly.wstaw_regule(
        conn,
        sprzedawca_nip=NIP_DOSTAWCY,
        kolumna_kosztu="15",
        prawo_do_odliczenia="czesciowe",
        proporcja=Decimal("0.5"),
        podstawa_czesciowego="pojazd_86a",
        srodek_trwaly=False,
    )
    bez_rodzaju = _wstaw_fakture_zakupu(conn, nr_ksef="RG-BEZ")
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, bez_rodzaju, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15",
        )
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert "Samochód osobowy" in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?", (bez_rodzaju,)
    ).fetchone()[0] == 0

    # Reguła sama nie księguje: drugi zakup dostaje prawo i podstawę tak jak z formularza (wartości reguły).
    z_rodzajem = _wstaw_fakture_zakupu(conn, nr_ksef="RG-Z")
    wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, z_rodzajem, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15",
        odliczenie="czesciowe", proporcja=Decimal("0.5"), podstawa_czesciowego="pojazd_86a",
        samochod=uslugi_kpir.samochod_zakupu_z_pol("bez_limitu", None),
    )
    assert wynik.wpis_id is not None
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wynik.wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("1115.00")

    # Ten sam sprzedawca, zakup niebędący samochodem: jawnie podane pełne prawo jest decyzją człowieka i przechodzi.
    # Ręcznie: VAT 230 zł odliczony w całości, więc koszt to samo netto 1 000 zł.
    inny_zakup = _wstaw_fakture_zakupu(conn, nr_ksef="RG-P")
    pelny = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, inny_zakup, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15", odliczenie="pelne",
    )
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (pelny.wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("1000.00")
