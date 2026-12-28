"""Dostawa towaru od podatnika bez siedziby w Polsce, dla której nabywca rozlicza VAT
(art. 17 ust. 1 pkt 5 ustawy o VAT): faktura zakupu z flagą, K_31/K_32 po stronie sprzedaży,
K_42/K_43 po stronie zakupu, koszt w KPiR i odmowy, gdy brakuje warunku, którego program nie
ustali.

Oczekiwane kwoty liczone RĘCZNIE: podatek = podstawa × stawka (23 %, 8 %, 5 %), kurs × netto
zaokrąglony do grosza, VAT nieodliczony trafia do kosztu KPiR (art. 23 ust. 1 pkt 43 lit. a PIT)."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kpir import zamkniecie
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import korekty_vat
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import zakupy_zagraniczne
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, REPO_ROOT, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_jpk_v7m import _zapisz_config

_XSD = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"
_DOSTAWCA_DE = ("Dostawca Rhein GmbH", "DE", "DE123456789")
_NS = {"j": "http://crd.gov.pl/wzor/2025/12/19/14090/"}


@pytest.fixture
def _zegar_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    """Daty zapłaty z 2027 r. są z przyszłości dla zegara CI (2026 r.), więc zegar programu stoi po nich."""
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 12, 31, 10, 0, tzinfo=UTC))


@pytest.fixture
def cfg(tmp_path):
    return core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture(scope="module")
def walidator() -> WalidatorXSD:
    return WalidatorXSD(_XSD)


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="test", reason="test: dostawa art. 17 ust. 1 pkt 5")


def _dodaj(cfg, conn, **zmiany):
    dane = dict(
        numer_faktury="DE-0001",
        nazwa_dostawcy=_DOSTAWCA_DE[0],
        kraj_dostawcy=_DOSTAWCA_DE[1],
        nr_vat_dostawcy=_DOSTAWCA_DE[2],
        adres_dostawcy="Testowa 1, Berlin",
        data_wystawienia="2026-10-05",
        data_wykonania="2026-10-05",
        data_zaplaty="2026-10-20",
        waluta="PLN",
        kwota_netto="10000,00",
        odliczenie="pelne",
        towar_art17=True,
        stawka_vat="23",
        oswiadczenie_art17=True,
        kolumna_kosztu="15",
    )
    dane.update(zmiany)
    return zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(cfg, conn, kontekst=_kontekst(), **dane)


def _wiersze_xml(xml: bytes, element: str) -> list[dict[str, str]]:
    korzen = etree.fromstring(xml)
    return [
        {etree.QName(p).localname: (p.text or "") for p in wiersz}
        for wiersz in korzen.iterfind(f".//j:{element}", _NS)
    ]


def _rzad(conn, sql: str) -> list[tuple]:
    """Wiersze jako krotki: usługa ustawia `sqlite3.Row` na wspólnym połączeniu."""
    return [tuple(w) for w in conn.execute(sql).fetchall()]


def _jpk(conn, cfg, okres):
    _zapisz_nadwyzke_otwarcia_testu(conn, okres, Decimal("0"))
    return v7m.generuj(conn, cfg, okres, data_wytworzenia=datetime(2026, 12, 20, 8, 0, 0))


def test_dostawa_art17_od_2027_bez_odpowiedzi_o_zwolnieniu_wymienia_art_82(cfg, conn):
    """Od 1.01.2027 odpowiedź o zwolnieniu u dostawcy jest obowiązkowa, a odmowa wymienia art. 82 ust. 3, bo ust. 1k
    wyłącza pkt 5 także dla dostawy zwolnionej na tej podstawie."""
    with pytest.raises(NieprawidloweDaneError, match="art. 82 ust. 3") as blad:
        _dodaj(cfg, conn, data_wykonania="2027-03-10", data_zaplaty="")

    assert blad.value.kod == "rejestr_vat.zakup_towaru_art17"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0


def test_adres_dostawcy_przy_art17_zapisuje_sie_w_fakturze_zakupu(cfg, conn):
    """Adres dostawcy przy dostawie z art. 17 idzie do faktury zakupu w tym samym zapisie co ona, zamiast odmowy
    i polecenia `kpir zaksieguj adres-dostawcy`. Dane fikcyjne: 10 000,00 zł netto, stawka 23 %, K_32 = 2 300,00 zł."""
    wynik = _dodaj(cfg, conn, adres_dostawcy="Hauptstrasse 1, 10115 Berlin, Niemcy")

    assert wynik.pola_jpk == "K_31/K_32"
    assert tuple(
        conn.execute(
            "SELECT sprzedawca_adres, art17_dostawa FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
        ).fetchone()
    ) == ("Hauptstrasse 1, 10115 Berlin, Niemcy", 1)


def test_dostawa_10000_zl_23_proc_daje_2300_nalezny_i_naliczony_w_jpk(cfg, conn, walidator):
    """Obowiązek 5.10.2026 (dostawa; zapłata 20.10 jest później). Podatek 10 000 × 23 % = 2 300 zł.
    Sprzedaż K_31/K_32 i zakup K_42/K_43 w JPK za październik, deklaracja P_31/P_32 i P_38 = 2 300."""
    wynik = _dodaj(cfg, conn)

    assert wynik.pola_jpk == "K_31/K_32"
    assert wynik.okres_vat == "2026-10"
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert wynik.koszt_pln == Decimal("10000.00")
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]
    assert _rzad(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [("10000.00", "2300.00")]
    flaga = conn.execute("SELECT art17_dostawa, art17_stawka, zrodlo FROM faktura_zakupu").fetchone()
    assert tuple(flaga) == (1, "23", "poza_ksef")

    wynik_jpk = _jpk(conn, cfg, "2026-10")
    assert walidator.waliduj(wynik_jpk.xml_bytes).ok is True
    sprzedaz = _wiersze_xml(wynik_jpk.xml_bytes, "SprzedazWiersz")
    assert [(w["K_31"], w["K_32"]) for w in sprzedaz] == [("10000.00", "2300.00")]
    zakup = _wiersze_xml(wynik_jpk.xml_bytes, "ZakupWiersz")
    assert [(w["K_42"], w["K_43"]) for w in zakup] == [("10000.00", "2300.00")]
    deklaracja = _wiersze_xml(wynik_jpk.xml_bytes, "PozycjeSzczegolowe")[0]
    # P_37 = P_31 = 10 000 (podstawy), P_38 = P_32 = 2 300 (należny), P_48 = K_43 = 2 300, P_51 = 0.
    # Pole zerowe XML pomija, więc brak elementu czytamy jako zero.
    assert {k: deklaracja.get(k, "0") for k in ("P_31", "P_32", "P_37", "P_38", "P_48", "P_51")} == {
        "P_31": "10000", "P_32": "2300", "P_37": "10000", "P_38": "2300", "P_48": "2300", "P_51": "0",
    }


def test_brak_prawa_do_odliczenia_nalezny_zostaje_a_vat_idzie_do_kosztu(cfg, conn, walidator):
    """Prawo `brak`: K_42/K_43 puste, a VAT 2 300 zł nieodliczony idzie do kosztu KPiR razem z netto
    (10 000 + 2 300 = 12 300). W deklaracji należny 2 300 zostaje bez odliczenia, więc P_51 = 2 300."""
    wynik = _dodaj(cfg, conn, odliczenie="brak")

    assert wynik.koszt_pln == Decimal("12300.00")
    assert _rzad(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [(None, None)]
    wynik_jpk = _jpk(conn, cfg, "2026-10")
    assert walidator.waliduj(wynik_jpk.xml_bytes).ok is True
    deklaracja = _wiersze_xml(wynik_jpk.xml_bytes, "PozycjeSzczegolowe")[0]
    assert (deklaracja.get("P_38", "0"), deklaracja.get("P_48", "0"), deklaracja.get("P_51", "0")) == (
        "2300", "0", "2300",
    )


def test_faktura_w_euro_kurs_kosztu_i_kurs_vat_z_dnia_obowiazku(cfg, conn):
    """1 000 EUR × kurs PIT 4,3100 = 4 310,00 zł (koszt). Dzień obowiązku 10.11.2026, kurs VAT 4,2000:
    1 000 × 4,2000 = 4 200,00 zł podstawy VAT, 23 % = 966,00 zł należnego i naliczonego."""
    wynik = _dodaj(
        cfg, conn,
        data_wystawienia="2026-11-10", data_wykonania="2026-11-10", data_zaplaty="2026-11-25",
        waluta="EUR", kwota_netto="1000,00", kurs_nbp="4,3100", tabela_nbp="173/A/NBP/2026",
        kurs_vat="4,2000", tabela_vat="232/A/NBP/2026",
    )

    assert wynik.koszt_pln == Decimal("4310.00")
    assert wynik.podatek_import_pln == Decimal("966.00")
    assert wynik.okres_vat == "2026-11"
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("4200.00", "966.00")]
    assert _rzad(conn, "SELECT k_42, k_43 FROM rejestr_vat_zakup") == [("4200.00", "966.00")]


def test_dostawa_niezaplacona_ma_obowiazek_w_dniu_dostawy(cfg, conn, walidator):
    """Dostawa 5.10.2026, faktura jeszcze niezapłacona (brak daty zapłaty). Obowiązek powstaje w dniu dostawy
    (art. 19a ust. 1), więc VAT 10 000 × 23 % = 2 300 zł idzie do JPK za październik. Data zapłaty w bazie pusta."""
    wynik = _dodaj(cfg, conn, data_zaplaty="")

    assert wynik.okres_vat == "2026-10"
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert _rzad(conn, "SELECT data_zaplaty FROM faktura_zakupu") == [(None,)]
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]
    assert walidator.waliduj(_jpk(conn, cfg, "2026-10").xml_bytes).ok is True


def test_import_uslug_bez_zaplaty_wchodzi_z_data_wykonania(cfg, conn):
    """Import usług bez zapłaty (faktura niezapłacona): obowiązek przypada z wykonaniem usługi (art. 19a ust. 1),
    a nie z datą wystawienia. Ręcznie: wykonana 5.10.2026, netto 1000,00 PLN, VAT 23 % = 230,00 zł, okres VAT 2026-10.
    W bazie data zapłaty zostaje pusta (NULL)."""
    wynik = zakupy_zagraniczne.dodaj_i_zaksieguj_zakup_zagraniczny(
        cfg, conn, kontekst=_kontekst(), numer_faktury="US-1", nazwa_dostawcy="Vendor Inc",
        kraj_dostawcy="US", nr_vat_dostawcy="US123456789", adres_dostawcy="Gamma Street 1, Austin TX",
        data_wystawienia="2026-10-05",
        data_wykonania="2026-10-05", data_zaplaty="", waluta="PLN", kwota_netto="1000,00",
        odliczenie="pelne", stawka_vat="23", potwierdzam_art_28b=True,
    )

    assert wynik.okres_vat == "2026-10"
    assert wynik.podatek_import_pln == Decimal("230.00")
    assert _rzad(conn, "SELECT data_zaplaty, data_obowiazku FROM faktura_zakupu") == [(None, "2026-10-05")]


def test_zaplata_przed_dostawa_to_odmowa_bez_zapisu(cfg, conn):
    """Zapłata 30.09 przed dostawą 5.10. Obowiązek przy zapłacie dotyczy tylko otrzymanej kwoty (art. 19a ust. 8),
    a program kwoty zaliczki nie zna. Dawniej cała dostawa 10 000 zł × 23 % = 2 300 zł szła za wrzesień. Teraz
    odmowa i zero wierszy."""
    with pytest.raises(NieprawidloweDaneError, match="jest przed dostawą"):
        _dodaj(cfg, conn, data_zaplaty="2026-09-30")

    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


def test_zaplata_calej_faktury_przed_dostawa_daje_obowiazek_w_dniu_zaplaty(cfg, conn):
    """Faktura 10 000 zł zapłacona w całości 30.09, dostawa 5.10. Potwierdzona zapłata całości przesuwa obowiązek na
    30.09 (art. 19a ust. 8), więc VAT 10 000 × 23 % = 2 300 zł idzie do JPK za wrzesień, a nie za październik."""
    wynik = _dodaj(cfg, conn, data_zaplaty="2026-09-30", zaplata_calosc=True)

    assert wynik.okres_vat == "2026-09"
    assert wynik.podatek_import_pln == Decimal("2300.00")
    assert _rzad(conn, "SELECT okres, k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("2026-09", "10000.00", "2300.00")]
    assert _rzad(conn, "SELECT okres, k_42, k_43 FROM rejestr_vat_zakup") == [("2026-09", "10000.00", "2300.00")]


def test_zaplata_w_dniu_dostawy_nie_przesuwa_okresu_vat(cfg, conn):
    """Zapłata równa dniu dostawy (5.10) nie jest przed dostawą: obowiązek zostaje w dniu dostawy, 10 000 × 23 % =
    2 300 zł idzie do JPK za październik."""
    wynik = _dodaj(cfg, conn, data_zaplaty="2026-10-05")

    assert wynik.okres_vat == "2026-10"
    assert _rzad(conn, "SELECT okres FROM rejestr_vat_dostawa_art17") == [("2026-10",)]


@pytest.mark.parametrize(
    ("zmiana", "fragment"),
    [
        ({"oswiadczenie_art17": None}, "oświadczenie dostawcy"),
        ({"oswiadczenie_art17": False}, "Bez oświadczenia dostawcy"),
        ({"stawka_vat": None}, "stawkę VAT"),
        ({"stawka_vat": "7"}, "stawkę VAT"),
        ({"kwota_vat": "230,00"}, "polskim VAT"),
        ({"kraj_dostawcy": "PL", "nr_vat_dostawcy": "1234567890"}, "z Polski"),
        ({"usluga_zwolniona": False}, "Przed 1.01.2027"),
        ({"vat_do_kosztow": True}, "importu usług"),
        ({"odliczenie": None}, "prawo do odliczenia"),
        ({"zaplata_calosc": True}, "ma sens tylko"),
    ],
)
def test_brak_warunku_to_odmowa_bez_zapisu(cfg, conn, zmiana, fragment):
    with pytest.raises(NieprawidloweDaneError, match=fragment):
        _dodaj(cfg, conn, **zmiana)

    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM rejestr_vat_zakup").fetchone()[0] == 0


@pytest.mark.parametrize("status", ["niezarejestrowany", "zwolniony"])
def test_nabywca_bez_statusu_czynnego_to_odmowa_z_obowiazkiem_vat_9m(cfg, conn, monkeypatch, status):
    # Status czyta kartoteka VAT (sprawdzona w `podatki.profil`), tu tylko wymuszamy wynik odczytu.
    # Art. 17 ust. 1 pkt 5 lit. b obejmuje też zwolnionego z siedzibą w kraju: podatek jest należny,
    # a program go nie deklaruje, więc odmowa ma wskazać VAT-9M, nie twierdzić, że przepis nie dotyczy nabywcy.
    monkeypatch.setattr(podatki_profil, "status_vat_biezacy", lambda cfg_, conn_, dzien: status)

    with pytest.raises(NieprawidloweDaneError, match="art. 99 ust. 9") as blad:
        _dodaj(cfg, conn)
    assert "Art. 17 ust. 1 pkt 5 lit. b" in str(blad.value)
    assert "nie dotyczy" not in str(blad.value)
    assert conn.execute("SELECT count(*) FROM faktura_zakupu").fetchone()[0] == 0


@pytest.mark.usefixtures("_zegar_2027")
def test_od_2027_zwolnienie_dostawcy_wylacza_art17(cfg, conn):
    # Od 1.01.2027 art. 17 ust. 1k wyłącza pkt 5 dla dostawy zwolnionej u dostawcy: odmowa bez zapisu.
    with pytest.raises(NieprawidloweDaneError, match="się nie stosuje"):
        _dodaj(
            cfg, conn,
            data_wystawienia="2027-03-10", data_wykonania="2027-03-10", data_zaplaty="2027-03-20",
            usluga_zwolniona=True,
        )
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0


@pytest.mark.usefixtures("_zegar_2027")
def test_od_2027_bez_odpowiedzi_o_zwolnieniu_to_odmowa(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="Od 1.01.2027 podaj"):
        _dodaj(
            cfg, conn,
            data_wystawienia="2027-03-10", data_wykonania="2027-03-10", data_zaplaty="2027-03-20",
            usluga_zwolniona=None,
        )
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0


@pytest.mark.usefixtures("_zegar_2027")
def test_od_2027_dostawa_niezwolniona_idzie_do_k31_k32(cfg, conn):
    # KPiR przyjmuje zakup dopiero z remanentem początkowym roku zakupu (wymagaj_remanent).
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    wynik = _dodaj(
        cfg, conn,
        data_wystawienia="2027-03-10", data_wykonania="2027-03-10", data_zaplaty="2027-03-20",
        usluga_zwolniona=False,
    )

    assert wynik.okres_vat == "2027-03"
    assert _rzad(conn, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]


def test_faktura_korygujaca_na_minus_to_odmowa_z_wycofaniem(cfg, conn):
    """Program nie wpisuje korekty dostawy na minus, a odmowa wskazuje wycofanie dostawy i wpisanie jej od nowa."""
    _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="dostawa-art17-anuluj"):
        _dodaj(cfg, conn, numer_faktury="DE-0002", kwota_netto="-1000,00")
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 1


def test_ta_sama_faktura_dwa_razy_to_odmowa(cfg, conn):
    _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="już w programie"):
        _dodaj(cfg, conn)
    assert conn.execute("SELECT count(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 1


def test_zmiana_prawa_po_zapisie_to_odmowa(cfg, conn):
    wynik = _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="przy zapisie faktury"):
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak"
        )
    assert conn.execute("SELECT k_43 FROM rejestr_vat_zakup").fetchone()[0] == "2300.00"


def test_cli_dostawa_art17_drukuje_k31_k32_i_zapisuje_koszt(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0001", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--kolumna", "15", "--towar-art17", "--stawka", "23", "--oswiadczenie-art17",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 0, wydruk
    assert "K_31/K_32" in wydruk and "2300.00" in wydruk
    assert "rejestr_vat_dostawa_art17" in wydruk
    baza = db.polacz(sciezka_bazy)
    try:
        assert _rzad(baza, "SELECT k_31, k_32 FROM rejestr_vat_dostawa_art17") == [("10000.00", "2300.00")]
    finally:
        baza.close()


def test_cli_dostawa_art17_bez_oswiadczenia_to_odmowa(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0002", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--kolumna", "15", "--towar-art17", "--stawka", "23",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "oświadczenie" in wydruk
    assert "Traceback" not in wydruk


def test_dostawa_art17_bez_kolumny_kosztu_odmawia_przed_zapisem(cfg, conn):
    # Kolumna kosztu nie ma domyślnej wartości przy dostawie towaru: 15 (pozostałe wydatki) byłaby zgadywaniem, w której
    # kolumnie kończy się koszt. Odmowa idzie przed fakturą, wierszem rejestru i wpisem KPiR.
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, kolumna_kosztu=None)

    assert blad.value.kod == "rejestr_vat.zakup_towaru_art17"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_dostawa_art17").fetchone()[0] == 0


def test_cli_dostawa_art17_bez_kolumny_to_odmowa(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()

    kod = main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0003", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--towar-art17", "--stawka", "23", "--oswiadczenie-art17",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "kolumny kosztu" in wydruk
    baza = db.polacz(sciezka_bazy)
    try:
        assert baza.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    finally:
        baza.close()


def _wycofaj(cfg, conn, faktura_id, *, data="2026-11-03", powod="błędna kwota netto", potwierdzam_inny_rok=False):
    return uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id, data_storna=data, powod=powod,
        rodzaj=uslugi_rejestr_vat.RODZAJ_DOSTAWA_ART17, potwierdzam_inny_rok=potwierdzam_inny_rok,
    )


def test_wycofana_dostawa_ma_znacznik_na_liscie_i_w_csv_bez_nowej_kolumny(cfg, conn):
    """Wycofana dostawa ma „wycofana” w polu stanu: w liście zakupów i w CSV, w kolumnie `status_ksiegowania`,
    bez nowej kolumny. Wpis w dzienniku wskazuje zapisany plik, a na dysku jest już nowa treść i nic nie czeka
    na ponowienie zapisu."""
    import csv
    import io
    import json

    from eliczydlo.ksef import pull as ksef_pull
    from eliczydlo.ksef.widok import faktury_zakupu_roku

    wynik = _dodaj(cfg, conn)
    (przed,) = [w for w in faktury_zakupu_roku(conn, 2026) if w.id == wynik.faktura_zakupu_id]
    assert przed.status_opis != "wycofana" and not przed.wycofana

    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    (po,) = [w for w in faktury_zakupu_roku(conn, 2026) if w.id == wynik.faktura_zakupu_id]
    assert po.status_opis == "wycofana" and po.wycofana
    wiersze = list(csv.DictReader(io.StringIO(ksef_pull.csv_faktur_zakupu(cfg, conn).decode("utf-8"))))
    assert len(wiersze) == 1
    assert wiersze[0]["status_ksiegowania"] == "wycofana"
    assert "anulowany_powod" not in wiersze[0]
    (wpis,) = conn.execute(
        "SELECT id, dane_po FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_wycofana_art17'"
    ).fetchall()
    plik = ksef_pull.sciezka_csv(cfg)
    assert json.loads(wpis[1])["plik_wynikowy"]["sciezka"] == str(plik)
    na_dysku = list(csv.DictReader(io.StringIO(plik.read_bytes().decode("utf-8"))))
    assert [w["status_ksiegowania"] for w in na_dysku] == ["wycofana"]
    # Wiersz oczekujący znika po udanym zapisie na dysk; zostałby tylko wtedy, gdyby zapis padł.
    assert conn.execute("SELECT COUNT(*) FROM plik_oczekujacy WHERE wpis_id = ?", (wpis[0],)).fetchone()[0] == 0


def test_wycofana_dostawa_odmawia_zaplaty_przed_zapisem(cfg, conn):
    """Zapłata wycofanej dostawy odmawia przed zapisem z kodem `bank.faktura_wycofana`: gotówka nie wchodzi do
    `zaplata_bez_rachunku`, komunikat MPP nie powstaje, a zapłata kasowa nie wchodzi do rejestru zakupu."""
    from eliczydlo.bank import przelew_mpp as bank_przelew_mpp
    from eliczydlo.bledy import BankError
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci
    from eliczydlo.uslugi import vat_kasowy as uslugi_vat_kasowy

    wynik = _dodaj(cfg, conn)
    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)
    faktura_id = wynik.faktura_zakupu_id

    with pytest.raises(NieprawidloweDaneError) as gotowka:
        uslugi_kontrahenci.zapisz_zaplate_bez_rachunku(
            conn, faktura_zakupu_id=faktura_id, data=date(2026, 11, 4), kwota_tekst="100,00", kontekst=_kontekst()
        )
    assert gotowka.value.kod == "bank.faktura_wycofana"
    assert conn.execute("SELECT COUNT(*) FROM zaplata_bez_rachunku").fetchone()[0] == 0

    with pytest.raises(BankError) as mpp:
        bank_przelew_mpp.komunikat_mpp_dla_faktury(conn, faktura_id, date(2026, 11, 4))
    assert mpp.value.kod == "bank.faktura_wycofana"

    with pytest.raises(NieprawidloweDaneError) as kasowa:
        uslugi_vat_kasowy.zaplac_zakup(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=faktura_id,
            data_zaplaty=date(2026, 11, 4), kwota="100,00",
        )
    assert kasowa.value.kod == "bank.faktura_wycofana"


def test_wycofanie_dostawy_przyjetej_jako_srodek_to_odmowa_bez_zapisu(cfg, conn):
    """Zakup przyjęty jako środek trwały nie ma storna: program nie cofa odpisów amortyzacyjnych, więc odmawia
    i nic nie zapisuje. Liczby ręcznie: netto 10 000,00 zł, VAT 2 300,00 zł, środek 12 300,00 zł (netto + VAT nieodliczony)."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    wynik = _dodaj(cfg, conn)
    conn.execute(
        "UPDATE rejestr_vat_zakup SET srodek_trwaly = 1 WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
    )
    uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        kontekst=_kontekst(),
        nazwa="Ploter",
        kst="491",
        data_przyjecia=date(2026, 10, 5),
        wartosc_poczatkowa=Decimal("12300.00"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
        faktura_zakupu_id=wynik.faktura_zakupu_id,
    )

    with pytest.raises(NieprawidloweDaneError, match="jest w ewidencji środków trwałych"):
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id)
    assert conn.execute(
        "SELECT anulowany_powod FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny'").fetchone()[0] == 0


def test_wycofana_dostawa_nie_ksieguje_sie_w_kpir_i_nie_wchodzi_do_listy(cfg, conn):
    """Dostawa netto 10 000,00 zł, VAT 2 300,00 zł, prawo pełne. Po wycofaniu odmowa przed zapisem: nowy wpis KPiR
    nie powstaje. Status księgowania ustawia się przy zaksięgowaniu, więc tu cofa się go ręcznie, żeby pokazać,
    że odmowa działa także wtedy, gdy zwykła ścieżka by ją przepuściła. Wycofana faktura nie jest na liście
    niezaksięgowanych."""
    from eliczydlo.uslugi import kpir as uslugi_kpir

    wynik = _dodaj(cfg, conn)
    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)
    conn.execute("UPDATE faktura_zakupu SET status_ksiegowania = 'niezaksiegowana' WHERE id = ?", (wynik.faktura_zakupu_id,))
    wpisy_przed = _rzad(conn, "SELECT COUNT(*) FROM kpir_wpis")

    with pytest.raises(NieprawidloweDaneError, match="jest wycofana") as blad:
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, wynik.faktura_zakupu_id, kontekst=_kontekst(), miesiac="2026-11", kolumna_kosztu="15"
        )
    assert blad.value.kod == "kpir.faktura_wycofana"
    assert _rzad(conn, "SELECT COUNT(*) FROM kpir_wpis") == wpisy_przed
    assert wynik.faktura_zakupu_id not in [z.faktura_zakupu_id for z in uslugi_kpir.zakupy_do_ksiegowania(conn)]


def test_wycofanie_dostawy_znakuje_wiersze_i_stornuje_koszt_w_kpir(cfg, conn):
    wynik = _dodaj(cfg, conn)

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert "Wycofano dostawę" in komunikat
    znacznik = [("błędna kwota netto", "2026-11-03")]
    assert _rzad(conn, "SELECT anulowany_powod, anulowano_data FROM rejestr_vat_dostawa_art17") == znacznik
    assert _rzad(conn, "SELECT anulowany_powod, anulowano_data FROM rejestr_vat_zakup") == znacznik
    # Pierwotny wpis koszt 10000,00 zostaje w KPiR. Storno w listopadzie, bez kosztów tego miesiąca,
    # nie zmniejsza kosztu poniżej zera: cała kwota 10000,00 idzie do przychodu w kol. 10 (art. 22 ust. 7d).
    assert _rzad(
        conn, "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki, zrodlo_typ FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy' ORDER BY id"
    ) == [
        ("0", "10000.00", "faktura_zakupu"),
        ("10000.00", "0", "dowod_wewnetrzny"),
    ]
    assert _rzad(conn, "SELECT miesiac FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy' ORDER BY id") == [("2026-10",), ("2026-11",)]


def test_wycofana_dostawa_nie_wchodzi_do_jpk(cfg, conn):
    wynik = _dodaj(cfg, conn)
    assert _wiersze_xml(_jpk(conn, cfg, "2026-10").xml_bytes, "SprzedazWiersz") != []

    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert _wiersze_xml(_jpk(conn, cfg, "2026-10").xml_bytes, "SprzedazWiersz") == []
    assert _wiersze_xml(_jpk(conn, cfg, "2026-10").xml_bytes, "ZakupWiersz") == []


def test_wycofanie_przepisuje_eksport_zakupu_za_rok_dostawy_i_storna(cfg, conn):
    """Eksport zakupu pomija wycofany wiersz (`anulowany_powod IS NULL`), ale plik zostaje, dopóki go nie zapisze
    `eksportuj_po_zmianie`. Dostawa z 5.10.2026 wycofana 4.01.2027: plik za 2026 (rok dostawy) i za 2027 (rok storna)
    ma być zapisany od nowa bez numeru DE-0001. Storno w 2027 wymaga remanentu początkowego tego roku."""
    from eliczydlo.uslugi import eksport as uslugi_eksport

    wynik = _dodaj(cfg, conn)
    katalog = cfg.sciezka("eksport")
    uslugi_eksport.eksportuj_po_zmianie(cfg, conn, 2026)
    assert "DE-0001" in (katalog / "rejestr-vat-zakup-2026.csv").read_text(encoding="utf-8")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 2), wartosc=Decimal("0"))

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2027-01-04", potwierdzam_inny_rok=True)

    assert "storno kosztu w KPiR w 2027-01" in komunikat
    assert "DE-0001" not in (katalog / "rejestr-vat-zakup-2026.csv").read_text(encoding="utf-8")
    assert "DE-0001" not in (katalog / "rejestr-vat-zakup-2027.csv").read_text(encoding="utf-8")


def _pozycja_wyciagu_bez_faktury(conn, *, kwota: str = "-12300.00", data: str = "2026-10-20") -> int:
    cur = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, pewnosc_dopasowania) VALUES ('PL61109010140000071219812874', ?, ?, "
        "'Zapłata rozdzielona', 'wyciag.mt940', 'mt940', 'hash-zaplata-rozdzielona', NULL)",
        (data, kwota),
    )
    return cur.lastrowid


def test_wycofanie_dostawy_z_zaplata_rozdzielona_na_faktury_odmawia_bez_zapisu(cfg, conn):
    """Zapłata 12 300,00 zł rozdzielona przydziałem na dostawę (`wyciag_pozycja_przypisanie_zakup`), a `faktura_zakupu_id`
    na pozycji pusty. Wycofanie widziało tylko tę kolumnę, więc przechodziło i przydział zostawał przy wycofanej fakturze.
    Teraz odmowa z numerem pozycji i drogą `bank cofnij-rozdzial-zakupu`, a faktura zostaje nietknięta."""
    wynik = _dodaj(cfg, conn)
    pozycja = _pozycja_wyciagu_bez_faktury(conn)
    conn.execute(
        "INSERT INTO wyciag_pozycja_przypisanie_zakup (pozycja_id, faktura_zakupu_id, kwota_grosze) VALUES (?, ?, ?)",
        (pozycja, wynik.faktura_zakupu_id, 1230000),
    )

    with pytest.raises(NieprawidloweDaneError, match="bank cofnij-rozdzial-zakupu") as blad:
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert str(pozycja) in str(blad.value)
    assert conn.execute(
        "SELECT anulowany_powod FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] == 1


def test_wycofanie_w_innym_miesiacu_tego_samego_roku_mowi_o_miesiacu_zakupu(cfg, conn):
    """Dostawa zaksięgowana w październiku 2026 (otwartym), wycofanie 3.11.2026. Storno idzie w listopad, więc komunikat
    mówi, że omyłka idzie w miesiącu zakupu (art. 22 ust. 7c), a nie w miesiącu storna."""
    wynik = _dodaj(cfg, conn)

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-11-03")

    assert "art. 22 ust. 7c" in komunikat
    assert "2026-10" in komunikat


def test_wycofanie_w_innym_roku_bez_potwierdzenia_odmawia_bez_zapisu(cfg, conn, _zegar_2027):
    """Dostawa zaksięgowana w grudniu 2026, wycofanie 5.01.2027. Storno wpadłby w inny rok, więc bez potwierdzenia
    program odmawia i nic nie zapisuje."""
    wynik = _dodaj(cfg, conn, data_wystawienia="2026-12-05", data_wykonania="2026-12-05", data_zaplaty="2026-12-05")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))

    with pytest.raises(NieprawidloweDaneError, match="inny rok") as blad:
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2027-01-05")
    assert "--potwierdzam" not in str(blad.value)
    assert "potwierdź to świadomie" in str(blad.value)

    assert conn.execute(
        "SELECT anulowany_powod FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'dowod_wewnetrzny' AND rok = 2027"
    ).fetchone()[0] == 0


def test_wycofanie_w_innym_roku_z_potwierdzeniem_mowi_o_miesiacu_zakupu(cfg, conn, _zegar_2027):
    wynik = _dodaj(cfg, conn, data_wystawienia="2026-12-05", data_wykonania="2026-12-05", data_zaplaty="2026-12-05")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))

    komunikat = uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
        cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id,
        data_storna="2027-01-05", powod="błędna kwota netto", rodzaj=uslugi_rejestr_vat.RODZAJ_DOSTAWA_ART17,
        potwierdzam_inny_rok=True,
    )

    assert "art. 22 ust. 7c" in komunikat
    assert "2026-12" in komunikat


def _zaplata_z_wyciagu(conn, faktura_id: int, *, kwota: str = "-12300.00", data: str = "2026-10-20") -> int:
    cur = conn.execute(
        "INSERT INTO wyciag_pozycja (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla, "
        "hash_pozycji, faktura_zakupu_id, pewnosc_dopasowania) VALUES ('PL61109010140000071219812874', ?, ?, "
        "'Zapłata DE-0001', 'wyciag.mt940', 'mt940', 'hash-zaplata-dostawy', ?, 'pewne')",
        (data, kwota, faktura_id),
    )
    return cur.lastrowid


def test_wycofanie_dostawy_z_zaplata_rozpina_pozycje_wyciagu(cfg, conn):
    """Zapłata przypisana do dostawy wraca do nierozliczonych w tej samej transakcji co wycofanie. Pozycja wyciągu to
    fakt z banku, więc zostaje, a jej przypisanie do wycofanej faktury znika. Komunikat podaje, która pozycja wróciła."""
    wynik = _dodaj(cfg, conn)
    pozycja = _zaplata_z_wyciagu(conn, wynik.faktura_zakupu_id)

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert _rzad(conn, "SELECT id, faktura_zakupu_id, pewnosc_dopasowania FROM wyciag_pozycja") == [(pozycja, None, None)]
    assert (
        f"Pozycje wyciągu wracają do nierozliczonych: 2026-10-20, 12300,00 zł (pozycja wyciągu id {pozycja})"
        in komunikat
    )
    assert "Zapłaty gotówkowe" not in komunikat


def test_wycofanie_podaje_zaplate_gotowka_bez_wyciagu_z_data_i_kwota(cfg, conn):
    """Zapłata gotówką bez rachunku nie przechodzi przez wyciąg, więc nie ma pozycji wyciągu do rozpięcia. Wiersz zostaje
    przy wycofanej fakturze, a komunikat wymienia go z datą i kwotą i mówi, jak zapisać go przy nowej fakturze.
    Ręcznie: zapłata 5 000,00 zł 21.10.2026."""
    wynik = _dodaj(cfg, conn)
    conn.execute(
        "INSERT INTO zaplata_bez_rachunku (faktura_zakupu_id, data, kwota) VALUES (?, ?, ?)",
        (wynik.faktura_zakupu_id, "2026-10-21", "5000.00"),
    )

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert "Zapłaty gotówkowe bez rachunku zostają przy wycofanej fakturze: 2026-10-21, 5000,00 zł" in komunikat
    assert "kontrahenci zaplata-bez-rachunku --faktura ID --kwota KWOTA --data RRRR-MM-DD" in komunikat
    assert "Pozycje wyciągu" not in komunikat
    assert _rzad(conn, "SELECT data, kwota FROM zaplata_bez_rachunku") == [("2026-10-21", "5000.00")]


def test_wycofanie_stornuje_roznice_kursowa_zaplaty_w_kpir(cfg, conn):
    """Zapłata 10 015,00 zł za dostawę wyceną netto 10 000,00 zł po kursie NBP: różnica 15,00 zł kosztu. Wiersz
    `roznica_kursowa` wpisano wprost (zapłata w walucie obcej wymagałaby innej faktury), a wpis KPiR różnicy zapisano
    funkcją programu. Po wycofaniu w listopadzie storno różnicy (-15,00 zł kosztu) i storno zakupu wchodzą w ten sam
    miesiąc. Koszty listopada przed nimi są zerowe, więc łączne zmniejszenie 15,00 + 10 000,00 zł nie schodzi poniżej zera:
    koszty listopada zostają 0, a 10 015,00 zł idzie do kol. 10 (art. 22 ust. 7c i 7d ustawy o PIT). Wiersz różnicy znika,
    a pozycja wyciągu wraca do nierozliczonych."""
    wynik = _dodaj(cfg, conn)
    pozycja = _zaplata_z_wyciagu(conn, wynik.faktura_zakupu_id, kwota="-10015.00")
    kursowy = kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=2026,
        miesiac="2026-10",
        data_zdarzenia=date(2026, 10, 20),
        numer_dowodu="DE-0001",
        opis="Różnica kursowa art. 24c do faktury DE-0001",
        kol10=Decimal("0"),
        kol15=Decimal("15.00"),
    )
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, "
        "kwota_waluty, wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, NULL, '2026-10-20', '10000.00', '10000.00', '10015.00', NULL, ?)",
        (pozycja, wynik.faktura_zakupu_id, kursowy),
    )

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert "stornowana w KPiR: 1 wpis(y)" in komunikat
    assert _rzad(conn, "SELECT count(*) FROM roznica_kursowa") == [(0,)]
    assert _rzad(conn, "SELECT faktura_zakupu_id FROM wyciag_pozycja") == [(None,)]
    assert _rzad(conn, "SELECT kol15_pozostale_wydatki, miesiac FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy' ORDER BY id") == [
        ("10000.00", "2026-10"),
        ("15.00", "2026-10"),
        ("0", "2026-11"),
        ("0", "2026-11"),
    ]
    listopad = _rzad(
        conn, "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-11'"
    )
    assert sum(Decimal(przychod) for przychod, _ in listopad) == Decimal("10015.00")
    assert sum(Decimal(koszt) for _, koszt in listopad) == Decimal("0")
    assert _rzad(
        conn,
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
        "WHERE storno_faktury_zakupu_id IS NOT NULL",
    ) == [("10000.00", "0")]


def test_ta_sama_faktura_po_wycofaniu_wchodzi_ponownie(cfg, conn):
    wynik = _dodaj(cfg, conn)
    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    ponownie = _dodaj(cfg, conn)

    assert ponownie.faktura_zakupu_id != wynik.faktura_zakupu_id
    assert _rzad(conn, "SELECT count(*) FROM rejestr_vat_dostawa_art17") == [(2,)]
    assert _rzad(conn, "SELECT count(*) FROM rejestr_vat_dostawa_art17 WHERE anulowany_powod IS NULL") == [(1,)]


def test_wycofanie_bez_powodu_to_odmowa_bez_zapisu(cfg, conn):
    wynik = _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="Podaj powód"):
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, powod="   ")

    assert _rzad(conn, "SELECT anulowany_powod FROM rejestr_vat_zakup") == [(None,)]
    assert _rzad(conn, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy'") == [(1,)]


def test_druga_proba_wycofania_tej_samej_dostawy_to_odmowa(cfg, conn):
    wynik = _dodaj(cfg, conn)
    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    with pytest.raises(NieprawidloweDaneError, match="już wycofana"):
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert _rzad(conn, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy'") == [(2,)]


def test_wycofanie_przed_dniem_wystawienia_to_odmowa(cfg, conn):
    wynik = _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="przed wystawieniem"):
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-09-30")

    assert _rzad(conn, "SELECT anulowany_powod FROM faktura_zakupu") == [(None,)]


def test_wycofanie_w_zamknietym_miesiacu_vat_mowi_usun_z_jpk_nie_dopisz(cfg, conn):
    """Miesiąc obowiązku VAT dostawy zamknięty, storno w otwartym listopadzie: odmowa dotyczy miesiąca VAT, a droga
    wyjścia mówi, że wpis trzeba z JPK usunąć poza programem, a nie dopisać. Nic nie zapisano."""
    wynik = _dodaj(cfg, conn)
    zamkniecie.zamknij_miesiac(conn, "2026-10")

    with pytest.raises(NieprawidloweDaneError, match="zamknięty") as blad:
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-11-03")

    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert "usuń ją z tego JPK poza programem" in str(blad.value)
    assert "dopisz" not in str(blad.value)
    assert _rzad(conn, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") == [(None,)]


def test_zamkniety_miesiac_kpir_to_odmowa_bez_zapisu(cfg, conn):
    """Storno w zamkniętym listopadzie odmawia. Odmowa nie podpowiada innej daty: omyłkę koryguje się w miesiącu zakupu."""
    wynik = _dodaj(cfg, conn)
    zamkniecie.zamknij_miesiac(conn, "2026-11")

    with pytest.raises(NieprawidloweDaneError, match="zamknięty") as blad:
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-11-03")

    assert "Omyłkę koryguje się w miesiącu zakupu, nie wycofaniem z inną datą." in str(blad.value)
    assert "otwartym" not in str(blad.value)

    assert _rzad(conn, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") == [(None,)]
    assert _rzad(conn, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy'") == [(1,)]


def test_zamkniety_miesiac_obowiazku_vat_to_odmowa_bez_zapisu_takze_ze_stornem_pozniej(cfg, conn):
    """Obowiązek VAT dostawy to 2026-10. Po zamknięciu października storno w otwartym listopadzie nie pomaga: wiersze
    rejestru leżą w zamkniętym miesiącu. Żaden wiersz bazy się nie zmienia."""
    wynik = _dodaj(cfg, conn)
    zamkniecie.zamknij_miesiac(conn, "2026-10")
    przed = list(conn.iterdump())

    with pytest.raises(NieprawidloweDaneError, match="zamknięty") as blad:
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-11-03")

    assert blad.value.kod == "rejestr_vat.zamkniety_miesiac"
    assert list(conn.iterdump()) == przed


def test_zlozony_jpk_nie_blokuje_wycofania_tylko_mowi_o_korekcie(cfg, conn):
    wynik = _dodaj(cfg, conn)
    zlozenia_model.zapisz(
        conn, kanal="inny", rodzaj="JPK_V7M", zlozono="2026-11-20", status="przyjete", zrodlo="recznie",
        okres="2026-10",
    )

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert "korektę ewidencji" in komunikat
    assert _rzad(conn, "SELECT anulowany_powod FROM rejestr_vat_zakup") == [("błędna kwota netto",)]


def test_cli_dostawa_art17_anuluj_stornuje_i_drukuje_komunikat(cfg, tmp_path, capsys):
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()
    konfig = ["--config", str(tmp_path / "config.toml")]
    assert main(konfig + [
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0001", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--kolumna", "15", "--towar-art17", "--stawka", "23", "--oswiadczenie-art17",
    ]) == 0
    capsys.readouterr()

    kod = main(konfig + [
        "rejestr-vat", "dostawa-art17-anuluj", "--id", "1", "--data", "2026-11-03", "--powod", "błędna kwota",
    ])

    wydruk = capsys.readouterr().out
    assert kod == 0, wydruk
    assert "Wycofano dostawę" in wydruk
    baza = db.polacz(sciezka_bazy)
    try:
        assert _rzad(baza, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") == [("błędna kwota",)]
        assert _rzad(baza, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy'") == [(2,)]
    finally:
        baza.close()


_ADRES_DOSTAWCY_RHEIN = "Musterstrasse 1, 50667 Koeln"


def test_jpk_pkpir_po_wycofaniu_przechodzi_xsd_a_storno_bierze_kontrahenta_z_faktury(tmp_path, conn):
    """Dostawa z Niemiec 10 000,00 zł netto w październiku, wycofana 3.11. Storno nie wskazywało faktury zakupu,
    więc JPK_PKPiR za rok odmawiał (`jpk.brak_adresu_kontrahenta`). Teraz storno bierze K_5B z faktury. Ręcznie:
    koszt 10 000,00 zł w październiku; w listopadzie nie ma kosztów, więc cała kwota storna idzie do kol. 10
    = 10 000,00 zł. Adres pojawia się dwa razy: w wierszu zakupu i w wierszu storna."""
    from eliczydlo.jpk import pkpir
    from eliczydlo.kpir import zamkniecie_roku
    from tests.test_jpk_pkpir import _XSD_SCIEZKA as xsd_pkpir
    from tests.test_jpk_pkpir import _ZNACZNIK as znacznik
    from tests.test_jpk_pkpir import _zapisz_config_pkpir

    cfg_pkpir = core_config.wczytaj(sciezka_config=_zapisz_config_pkpir(tmp_path))
    # Adres dostawcy idzie do faktury w tym samym zapisie co ona, więc nie ma czego uzupełniać osobno.
    wynik = _dodaj(cfg_pkpir, conn, adres_dostawcy=_ADRES_DOSTAWCY_RHEIN)
    _wycofaj(cfg_pkpir, conn, wynik.faktura_zakupu_id)
    for miesiac in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"2026-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=2026, data_spisu=date(2026, 12, 31), wartosc=Decimal("0"))

    xml = pkpir.generuj(conn, cfg_pkpir, 2026, data_wytworzenia=znacznik).xml_bytes

    assert WalidatorXSD(xsd_pkpir).waliduj(xml).ok
    assert b"<K_8>10000.00</K_8>" in xml
    assert xml.count(_ADRES_DOSTAWCY_RHEIN.encode()) == 2


def test_storno_dzieli_kwote_do_kosztow_miesiaca_a_nadwyzke_daje_do_przychodu(cfg, conn):
    """Zakup 10 000,00 zł w październiku. W listopadzie są koszty 4 000,00 zł (wpis dowodu wewnętrznego).
    Storno 10 000,00 zł w listopadzie zmniejsza koszty listopada do ich wysokości (4 000,00 zł), a nadwyżka
    6 000,00 zł idzie do kol. 10 (art. 22 ust. 7c i 7d). Ręcznie: 10 000 - 4 000 = 6 000."""
    wynik = _dodaj(cfg, conn)
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol9_wartosc_sprzedanych_towarow, "
        "kol10_pozostale_przychody, kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, "
        "kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br, zrodlo_typ) "
        "VALUES (2026, 99, '2026-11', '2026-11-02', 'Koszt listopadowy', '0', '0', '0', '0', '0', '0', "
        "'4000.00', '4000.00', '0', 'dowod_wewnetrzny')"
    )
    conn.commit()

    storno_id = kpir_model.zaksieguj_storno_zakupu(
        conn, faktura_zakupu_id=wynik.faktura_zakupu_id, data_zdarzenia=date(2026, 11, 3),
        opis_wycofania="dostawa wycofana",
    )

    assert _rzad(
        conn,
        f"SELECT kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, kol11_razem_przychod, "
        f"kol15_pozostale_wydatki, kol16_razem_wydatki, storno_faktury_zakupu_id FROM kpir_wpis WHERE id = {storno_id}",
    ) == [("0", "6000.00", "6000.00", "-4000.00", "-4000.00", wynik.faktura_zakupu_id)]


def test_drugie_storno_tej_samej_faktury_to_odmowa_bez_wiersza(cfg, conn):
    from eliczydlo.bledy import KpirError

    wynik = _dodaj(cfg, conn)
    kpir_model.zaksieguj_storno_zakupu(
        conn, faktura_zakupu_id=wynik.faktura_zakupu_id, data_zdarzenia=date(2026, 11, 3),
        opis_wycofania="dostawa wycofana",
    )

    with pytest.raises(KpirError, match="już stornowany") as blad:
        kpir_model.zaksieguj_storno_zakupu(
            conn, faktura_zakupu_id=wynik.faktura_zakupu_id, data_zdarzenia=date(2026, 11, 4),
            opis_wycofania="dostawa wycofana",
        )
    assert blad.value.kod == "kpir.storno_juz_zaksiegowane"
    assert _rzad(conn, "SELECT count(*) FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL") == [(1,)]


def test_wycofana_dostawa_nie_daje_korekty_rocznej_a_ponowny_wpis_daje_jedna(cfg, conn, monkeypatch):
    """Netto 10 000,00 zł, VAT 2 300,00 zł, proporcja z art. 90 w roku zakupu 0,60 (obrót roku poprzedniego
    ustawiony w teście). Dostawa wycofana i wpisana ponownie, proporcja roczna 0,70 (obrót 700 z 1000 ustawiony w teście,
    bo sprzedaż to osobny odczyt). Ręcznie: VAT nieodliczony przy 0,60 = 2 300 x 0,40 = 920,00; przy 0,70 = 2 300 x 0,30
    = 690,00; różnica 230,00 zł. Wycofany wpis (też 0,60) nie daje korekty, więc K_45 jest jedna: dla wpisu ponownego."""
    from types import SimpleNamespace

    from eliczydlo.uslugi import korekty_vat

    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("0.60")))
    wynik = _dodaj(cfg, conn, odliczenie="proporcja-art90")
    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)
    ponownie = _dodaj(cfg, conn, odliczenie="proporcja-art90")
    monkeypatch.setattr(korekty_vat, "_obroty_roku", lambda _conn, _rok: (Decimal("700"), Decimal("1000")))

    assert korekty_vat.korekty_roczne(conn, 2026).zakup == {ponownie.faktura_zakupu_id: Decimal("230")}


def test_wycofana_faktura_nie_jest_zobowiazaniem_ani_kandydatem_do_zaplaty(cfg, conn):
    """Faktura zakupu 10 000,00 zł bez wyciągu. Przed wycofaniem jest zobowiązaniem w prognozie i kandydatem do
    przelewu o tej kwocie. Po wycofaniu ani jedno, ani drugie; ręczne przypisanie tej faktury to odmowa."""
    from eliczydlo.bank import dopasowanie as bank_dopasowanie
    from eliczydlo.bledy import BankError
    from eliczydlo.uslugi import prognoza_gotowki

    wynik = _dodaj(cfg, conn)
    kwota = Decimal(conn.execute(
        "SELECT brutto FROM faktura_zakupu WHERE id = ?", (wynik.faktura_zakupu_id,)
    ).fetchone()[0])
    dzien = date(2026, 11, 1)
    assert [z.numer for z in prognoza_gotowki._zakupy_prognozy(conn, dzien)] == ["DE-0001"]
    assert bank_dopasowanie._dopasuj_zakup(conn, kwota, "przelew", date(2026, 11, 5), "PLN") is not None

    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    assert prognoza_gotowki._zakupy_prognozy(conn, dzien) == ()
    assert bank_dopasowanie._dopasuj_zakup(conn, kwota, "przelew", date(2026, 11, 5), "PLN") is None
    with pytest.raises(BankError, match="jest wycofana") as blad:
        bank_dopasowanie._sprawdz_fakture_dopasowania(
            conn, "zakup", wynik.faktura_zakupu_id, -kwota, 0, "PLN"
        )
    assert blad.value.kod == "bank.faktura_wycofana"


def test_wycofana_faktura_nie_jest_na_liscie_sprawdzenia_rachunku(conn):
    """Faktura PL z NIP 1112223344 (dane syntetyczne) przekracza próg. Przed wycofaniem jest na liście do sprawdzenia
    rachunku przed przelewem; po wycofaniu już nie."""
    from eliczydlo.uslugi import kontrahenci

    conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip, "
        "data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, "
        "waluta, sciezka_xml, status_walidacji_xsd) "
        "VALUES (?, 'FZ/1', ?, 'Dostawca Sp. z o.o.', '1122003017', '2026-08-05', '2026-08-05', '2026-08-05', "
        "'2026-08-05', '10000.00', '2300.00', '12300.00', 'PLN', 'x.xml', 'ok')",
        ("9999999999-20260805-ABCDEF123456-B2", "1112223344"),
    )
    conn.commit()
    id_faktury = conn.execute("SELECT id FROM faktura_zakupu WHERE numer_faktury = 'FZ/1'").fetchone()[0]
    assert len(kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("1000"))) == 1

    conn.execute(
        "UPDATE faktura_zakupu SET anulowany_powod = 'błędna faktura', anulowano_data = '2026-11-03' WHERE id = ?",
        (id_faktury,),
    )
    conn.commit()
    assert kontrahenci.faktury_wymagajace_sprawdzenia(conn, prog=Decimal("1000")) == []


def _wiersz_wyciagu(plik, pozycja: int) -> dict[str, str]:
    with plik.open(encoding="utf-8", newline="") as f:
        return next(w for w in csv.DictReader(f) if w["id"] == str(pozycja))


def test_wycofanie_przepisuje_wyciagi_po_rozpieciu_zaplaty(cfg, conn):
    """`wyciagi-2026.csv` zapisano przed wycofaniem, więc wiersz zapłaty wskazuje wycofaną fakturę. Po wycofaniu
    pozycja wraca do nierozliczonych i w pliku ma puste `faktura_zakupu_id` i `pewnosc_dopasowania`."""
    from eliczydlo.uslugi import bank as uslugi_bank

    wynik = _dodaj(cfg, conn)
    pozycja = _zaplata_z_wyciagu(conn, wynik.faktura_zakupu_id)
    uslugi_bank.eksportuj_wyciagi(cfg, conn)
    plik = cfg.sciezka("eksport") / "wyciagi-2026.csv"
    assert _wiersz_wyciagu(plik, pozycja)["faktura_zakupu_id"] == str(wynik.faktura_zakupu_id)

    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    wiersz = _wiersz_wyciagu(plik, pozycja)
    assert wiersz["faktura_zakupu_id"] == ""
    assert wiersz["pewnosc_dopasowania"] == ""


def _roznica_kursowa_15_zl(conn, faktura_id: int, pozycja: int, *, data_platnosci: str, dzien: date) -> None:
    """Różnica 15,00 zł kosztu z zapłaty `pozycja`: wpis KPiR w miesiącu zapłaty i wiersz `roznica_kursowa`."""
    kursowy = kpir_model.zaksieguj_roznice_kursowa(
        conn,
        rok=dzien.year,
        miesiac=dzien.strftime("%Y-%m"),
        data_zdarzenia=dzien,
        numer_dowodu="DE-0001",
        opis="Różnica kursowa art. 24c do faktury DE-0001",
        kol10=Decimal("0"),
        kol15=Decimal("15.00"),
    )
    conn.execute(
        "INSERT INTO roznica_kursowa (pozycja_id, faktura_zakupu_id, faktura_sprzedazy_id, data_platnosci, "
        "kwota_waluty, wartosc_nbp_pln, wartosc_platnosci_pln, kurs_platnosci, kpir_wpis_id) "
        "VALUES (?, ?, NULL, ?, '10000.00', '10000.00', '10015.00', NULL, ?)",
        (pozycja, faktura_id, data_platnosci, kursowy),
    )


def test_storno_roznicy_idzie_w_miesiacu_zaplaty_gdy_zaplata_jest_pozniej_niz_wycofanie(cfg, conn):
    """Zapłata 20.11.2026, wycofanie 15.10.2026. Różnica 15,00 zł powstała przy zapłacie, więc jej storno -15,00 zł
    idzie w 2026-11, a nie w miesiącu wycofania. Storno faktury zostaje w 2026-10, gdzie jest koszt 10 000,00 zł."""
    wynik = _dodaj(cfg, conn)
    pozycja = _zaplata_z_wyciagu(conn, wynik.faktura_zakupu_id, data="2026-11-20")
    _roznica_kursowa_15_zl(conn, wynik.faktura_zakupu_id, pozycja, data_platnosci="2026-11-20", dzien=date(2026, 11, 20))

    komunikat = _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-10-15")

    assert "stornowana w KPiR: 1 wpis(y)" in komunikat
    assert _rzad(conn, "SELECT kol15_pozostale_wydatki, miesiac FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy' ORDER BY id") == [
        ("10000.00", "2026-10"),
        ("15.00", "2026-11"),
        ("-15.00", "2026-11"),
        ("-10000.00", "2026-10"),
    ]
    assert _rzad(conn, "SELECT count(*) FROM roznica_kursowa") == [(0,)]
    # Opis storna podaje Lp i rok wpisu różnicy (ten sam numer, który człowiek widzi w księdze), a nie id wiersza.
    lp_roznicy = _rzad(conn, "SELECT lp FROM kpir_wpis WHERE kol15_pozostale_wydatki = '15.00'")[0][0]
    assert _rzad(conn, "SELECT kol8_opis FROM kpir_wpis WHERE kol15_pozostale_wydatki = '-15.00'") == [
        (f"Storno różnicy kursowej wpisu Lp. {lp_roznicy} z 2026: dostawa wycofana",)
    ]


def test_storno_roznicy_i_zakupu_w_tym_samym_miesiacu_dziela_koszty_raz(cfg, conn):
    """Zapłata 20.10.2026 z różnicą 15,00 zł kosztu, wycofanie 3.11.2026 zakupu 10 000,00 zł. W listopadzie są koszty
    10,00 zł z dowodu wewnętrznego. Storno różnicy bierze z nich 10,00 zł (cała pula), a 5,00 zł nadwyżki idzie do kol. 10.
    Storno zakupu dostaje już pulę 0, więc nie zmniejsza kosztu, a całe 10 000,00 zł idzie do kol. 10. Ręcznie: łączne
    zmniejszenie 15,00 + 10 000,00 zł minus pula 10,00 zł to nadwyżka 10 005,00 zł w kol. 10; koszty listopada 0."""
    wynik = _dodaj(cfg, conn)
    pozycja = _zaplata_z_wyciagu(conn, wynik.faktura_zakupu_id, kwota="-10015.00", data="2026-10-20")
    _roznica_kursowa_15_zl(conn, wynik.faktura_zakupu_id, pozycja, data_platnosci="2026-10-20", dzien=date(2026, 10, 20))
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol9_wartosc_sprzedanych_towarow, "
        "kol10_pozostale_przychody, kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, "
        "kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br, zrodlo_typ) "
        "VALUES (2026, 99, '2026-11', '2026-11-02', 'Koszt listopadowy', '0', '0', '0', '0', '0', '0', "
        "'10.00', '10.00', '0', 'dowod_wewnetrzny')"
    )
    conn.commit()

    _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-11-03")

    listopad = _rzad(
        conn,
        "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-11' ORDER BY id",
    )
    assert len(listopad) == 3
    assert sum(Decimal(przychod) for przychod, _ in listopad) == Decimal("10005.00")
    assert sum(Decimal(koszt) for _, koszt in listopad) == Decimal("0")
    storno_zakupu = "SELECT kol10_pozostale_przychody FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL"
    assert _rzad(conn, storno_zakupu) == [("10000.00",)]


def test_storno_roznicy_w_zamknietym_miesiacu_odmawia_calego_wycofania(cfg, conn):
    """Zapłata 20.11.2026 w zamkniętym listopadzie: storno różnicy miałoby tam pójść, więc wycofanie odmawia całości.
    Nie zostaje ani storno faktury w październiku, ani rozpięta zapłata."""
    wynik = _dodaj(cfg, conn)
    pozycja = _zaplata_z_wyciagu(conn, wynik.faktura_zakupu_id, data="2026-11-20")
    _roznica_kursowa_15_zl(conn, wynik.faktura_zakupu_id, pozycja, data_platnosci="2026-11-20", dzien=date(2026, 11, 20))
    zamkniecie.zamknij_miesiac(conn, "2026-11")

    with pytest.raises(NieprawidloweDaneError, match="stornuje się w miesiącu 2026-11") as blad:
        _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-10-15")

    assert blad.value.kod == "kpir.miesiac_zamkniety"
    assert _rzad(conn, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") == [(None,)]
    assert _rzad(conn, "SELECT count(*) FROM kpir_wpis WHERE zrodlo_typ != 'remanent_poczatkowy'") == [(2,)]
    assert _rzad(conn, "SELECT count(*) FROM roznica_kursowa") == [(1,)]
    assert _rzad(conn, "SELECT faktura_zakupu_id FROM wyciag_pozycja") == [(wynik.faktura_zakupu_id,)]



def _cli_import_bez_zaplaty(cfg, tmp_path, *dodatkowe: str) -> int:
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()
    return main([
        "--config", str(tmp_path / "config.toml"),
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-USL-1", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05",
        "--waluta", "PLN", "--netto", "1000,00", "--odliczenie", "pelne", "--stawka", "23",
        "--potwierdzam-art-28b", *dodatkowe,
    ])


def test_cli_import_uslug_niezaplacona_zapisuje_obowiazek_z_wykonania(cfg, tmp_path, capsys):
    # Ręcznie: usługa wykonana 5.10.2026, netto 1000,00 zł, VAT importu 23 % = 230,00 zł, okres VAT 2026-10.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path, "--niezaplacona")

    assert kod == 0, capsys.readouterr().out
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT data_zaplaty, data_obowiazku, podatek_import_pln FROM faktura_zakupu") == [
            (None, "2026-10-05", "230.00")
        ]
    finally:
        baza.close()


def test_cli_import_uslug_bez_wyboru_zaplaty_to_odmowa_bez_zapisu(cfg, tmp_path, capsys):
    # Brak daty zapłaty i brak „--niezaplacona” to odmowa: program nie zgaduje dnia obowiązku VAT.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path)

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "--niezaplacona" in wydruk
    assert "Traceback" not in wydruk
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT COUNT(*) FROM faktura_zakupu") == [(0,)]
    finally:
        baza.close()


def test_cli_data_zaplaty_z_samych_spacji_to_odmowa_bez_zapisu(cfg, tmp_path, capsys):
    # Same spacje to nie data: bez odcięcia białych znaków przechodziły jako niezapłacona.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path, "--data-zaplaty", "   ")

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wydruk and "--niezaplacona" in wydruk
    assert "Traceback" not in wydruk
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT COUNT(*) FROM faktura_zakupu") == [(0,)]
    finally:
        baza.close()


def test_cli_data_zaplaty_z_samych_spacji_nie_koliduje_z_niezaplacona(cfg, tmp_path, capsys):
    # Pusta data (same spacje) razem z flagą to brak wyboru, więc zapis jak przy samym --niezaplacona.
    kod = _cli_import_bez_zaplaty(cfg, tmp_path, "--niezaplacona", "--data-zaplaty", "  ")

    assert kod == 0, capsys.readouterr().out
    baza = db.polacz(cfg.sciezka("baza_danych"))
    try:
        assert _rzad(baza, "SELECT data_zaplaty, data_obowiazku FROM faktura_zakupu") == [(None, "2026-10-05")]
    finally:
        baza.close()


def test_towar_art17_pojazd_50_bez_rodzaju_samochodu_odmawia_bez_wiersza(cfg, conn, monkeypatch):
    # Dostawa 10 000 zł netto, VAT 23 % = 2 300 zł. pojazd-50 daje podstawę pojazd_86a, więc bez rodzaju samochodu program
    # odmawia przed zapisem faktury. Z `bez_limitu` połowa VAT (1 150 zł) jest odliczona, a druga połowa wchodzi do kosztu:
    # 10 000 + 1 150 = 11 150 zł.
    monkeypatch.setattr(korekty_vat, "proporcja_roku", lambda _conn, _rok: SimpleNamespace(proporcja=Decimal("1")))
    with pytest.raises(NieprawidloweDaneError) as blad:
        _dodaj(cfg, conn, odliczenie="pojazd-50")
    assert blad.value.kod == "kpir.pojazd_86a_bez_rodzaju_samochodu"
    assert conn.execute("SELECT COUNT(*) FROM faktura_zakupu").fetchone()[0] == 0
    # Fixture zapisuje remanent początkowy jako wpis KPiR (zrodlo_typ = 'remanent_poczatkowy'), więc liczy się
    # tylko wpis z tej faktury.
    assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu'").fetchone()[0] == 0

    wynik = _dodaj(
        cfg, conn, odliczenie="pojazd-50",
        samochod=kpir_srodki_trwale.SamochodZakupu(rodzaj="bez_limitu"),
    )
    assert wynik.koszt_pln == Decimal("11150.00")


def test_wycofanie_dostawy_z_przelewem_na_dwie_faktury_wymienia_druga(cfg, conn):
    """Jeden przelew rozdzielony na dwie dostawy. Cofnięcie rozdziału zdejmuje przydziały obu faktur, więc odmowa
    wymienia drugą fakturę i mówi, że przelew trzeba rozdzielić ponownie. Nic nie zostaje zmienione."""
    pierwsza = _dodaj(cfg, conn)
    druga = _dodaj(cfg, conn, numer_faktury="DE-0002")
    pozycja = _pozycja_wyciagu_bez_faktury(conn)
    for faktura_id, grosze in ((pierwsza.faktura_zakupu_id, 600000), (druga.faktura_zakupu_id, 630000)):
        conn.execute(
            "INSERT INTO wyciag_pozycja_przypisanie_zakup (pozycja_id, faktura_zakupu_id, kwota_grosze) VALUES (?, ?, ?)",
            (pozycja, faktura_id, grosze),
        )

    with pytest.raises(NieprawidloweDaneError, match="DE-0002") as blad:
        _wycofaj(cfg, conn, pierwsza.faktura_zakupu_id)

    assert "bank rozdziel-zakupu" in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM wyciag_pozycja_przypisanie_zakup WHERE faktura_zakupu_id IN (?, ?)",
        (pierwsza.faktura_zakupu_id, druga.faktura_zakupu_id),
    ).fetchone()[0] == 2


def test_cli_dostawa_art17_w_innym_roku_bez_flagi_podpowiada_flage(cfg, tmp_path, capsys):
    """Storno w 2027 r. dostawy z zakupu w 2026 r. odmawia bez `--potwierdzam-inny-rok`, a wydruk mówi, jak to
    potwierdzić. Z flagą to samo polecenie zapisuje storno."""
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()
    konfig = ["--config", str(tmp_path / "config.toml")]
    assert main(konfig + [
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0001", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--kolumna", "15", "--towar-art17", "--stawka", "23", "--oswiadczenie-art17",
    ]) == 0
    capsys.readouterr()
    wycofanie = ["rejestr-vat", "dostawa-art17-anuluj", "--id", "1", "--data", "2027-01-05", "--powod", "błędna kwota"]

    kod = main(konfig + wycofanie)

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "inny rok" in wydruk
    assert "--potwierdzam-inny-rok" in wydruk

    kod = main(konfig + wycofanie + ["--potwierdzam-inny-rok"])

    assert kod == 0, capsys.readouterr().out


def test_dostawa_art17_w_zlozonym_kwietniu_mowi_o_korekcie_jpk(cfg, conn):
    # Dostawa 5.04.2026 (obowiązek w kwietniu), a JPK za 2026-04 już przyjęty. Dostawa wchodzi, a opis VAT mówi o korekcie
    # JPK za ten okres. Konto jdg w configu, więc zdanie podaje `jpk wyslij`.
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', '2026-04', '2026-05-25', 'przyjete', 'recznie')"
    )
    conn.commit()

    wynik = _dodaj(cfg, conn, data_wystawienia="2026-04-05", data_wykonania="2026-04-05", data_zaplaty="2026-04-20")

    assert wynik.okres_vat == "2026-04"
    assert "JPK za 2026-04 jest już złożony albo wysłany" in wynik.opis_vat
    assert "`jpk wyslij --okres 2026-04`" in wynik.opis_vat
def test_wycofanie_dostawy_z_rodzajem_importu_odmawia_przed_zapisem(cfg, conn):
    """Pomyłka rodzaju w drugą stronę: dostawa z art. 17 podana jako import usług. Odmowa wskazuje polecenie dostawy,
    a wiersze rejestru, faktura i KPiR zostają bez zmian. Przed poprawką usługa nie przyjmowała rodzaju (TypeError)."""
    wynik = _dodaj(cfg, conn)

    with pytest.raises(NieprawidloweDaneError, match="dostawa-art17-anuluj") as blad:
        uslugi_rejestr_vat.wycofaj_zakup_poza_ksef(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id,
            data_storna="2026-11-03", powod="pomyłka", rodzaj=uslugi_rejestr_vat.RODZAJ_IMPORT_USLUG,
        )

    assert blad.value.kod == "rejestr_vat.rodzaj_wycofania"
    # N3: odmowa mówi, którego przycisku i której sekcji użyć, nie tylko podaje polecenie.
    assert "w oknie przyciskiem „Wycofaj dostawę art. 17…”" in str(blad.value)
    assert "w sekcji „Wycofanie dostawy z art. 17”" in str(blad.value)
    assert _rzad(conn, "SELECT anulowany_powod FROM rejestr_vat_dostawa_art17") == [(None,)]
    assert _rzad(conn, "SELECT anulowany_powod FROM faktura_zakupu") == [(None,)]
    assert _rzad(conn, "SELECT count(*) FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL") == [(0,)]


def test_cli_import_uslug_anuluj_na_dostawie_odmawia_i_podaje_polecenie_dostawy(cfg, tmp_path, capsys):
    """Pomyłka w poleceniu: `import-uslug-anuluj` na fakturze dostawy z art. 17. Wydruk podaje `dostawa-art17-anuluj`,
    a baza nie dostaje znacznika."""
    sciezka_bazy = cfg.sciezka("baza_danych")
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    baza = db.polacz(sciezka_bazy)
    db.migruj(baza)
    zasiej_zbieg_tytulow(baza)
    oznacz_podmiot(baza)
    kpir_model.zapisz_remanent_poczatkowy(baza, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    oznacz_profil_vat(baza)
    baza.close()
    konfig = ["--config", str(tmp_path / "config.toml")]
    assert main(konfig + [
        "kpir", "zaksieguj", "zakup-zagraniczny",
        "--numer", "DE-0001", "--dostawca", _DOSTAWCA_DE[0], "--kraj", "DE", "--nr-vat", _DOSTAWCA_DE[2], "--adres-dostawcy", "Testowa 1, Berlin",
        "--data-wystawienia", "2026-10-05", "--data-wykonania", "2026-10-05", "--data-zaplaty", "2026-10-20",
        "--waluta", "PLN", "--netto", "10000,00", "--odliczenie", "pelne",
        "--kolumna", "15", "--towar-art17", "--stawka", "23", "--oswiadczenie-art17",
    ]) == 0
    capsys.readouterr()

    kod = main(konfig + ["rejestr-vat", "import-uslug-anuluj", "--id", "1", "--data", "2026-11-03", "--powod", "pomyłka"])

    wydruk = capsys.readouterr().out
    assert kod == 1
    assert "dostawa-art17-anuluj" in wydruk
    assert "Traceback" not in wydruk
    baza = db.polacz(sciezka_bazy)
    try:
        assert baza.execute("SELECT anulowany_powod FROM rejestr_vat_dostawa_art17").fetchone()[0] is None
    finally:
        baza.close()


def test_odliczenie_wycofanej_dostawy_nazywa_dostawe_i_jej_kod(cfg, conn):
    """Wycofana dostawa z art. 17 przy zmianie odliczenia: odmowa mówi „Dostawa z art. 17”, nie „Import usług”, i ma kod
    dostawy. Przed poprawką zdanie i kod były importowe."""
    wynik = _dodaj(cfg, conn)
    _wycofaj(cfg, conn, wynik.faktura_zakupu_id)

    with pytest.raises(NieprawidloweDaneError, match="Dostawa z art. 17 ust. 1 pkt 5 wycofana po zapisie") as blad:
        zakupy_zagraniczne.ustaw_odliczenie(
            cfg, conn, kontekst=_kontekst(), faktura_zakupu_id=wynik.faktura_zakupu_id, odliczenie="brak",
        )

    assert blad.value.kod == "rejestr_vat.dostawa_art17_anulowanie"
    assert "Import usług" not in str(blad.value)


def test_storno_zakupu_opisuje_lp_i_rok_wpisu_a_nie_numer_wiersza(cfg, conn):
    """Opis storna podaje Lp i rok wpisu zakupu, które człowiek widzi w księdze, a nie wewnętrzny id wiersza.

    Ręcznie: wpis 99 z września 2026 jest pierwszym wierszem tabeli, więc dostaje id 1. Zakup w październiku dostaje
    Lp 100 (Lp liczone jest w obrębie roku, MAX(lp)+1 = 100) i id 2. Opis storna ma więc brzmieć
    „Storno wpisu Lp. 100 z 2026: dostawa wycofana”. Stary kod wpisuje id 2, więc asercja na ten opis pada na nim."""
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol9_wartosc_sprzedanych_towarow, "
        "kol10_pozostale_przychody, kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, "
        "kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br, zrodlo_typ) "
        "VALUES (2026, 99, '2026-09', '2026-09-02', 'Wpis wcześniejszy', '0', '0', '0', '0', '0', '0', "
        "'0', '0', '0', 'dowod_wewnetrzny')"
    )
    conn.commit()
    wynik = _dodaj(cfg, conn)

    [(zakup_id, zakup_lp)] = _rzad(conn, "SELECT id, lp FROM kpir_wpis WHERE miesiac = '2026-10' ORDER BY id")
    assert zakup_lp != zakup_id, "scenariusz wymaga, żeby Lp zakupu różniło się od id wiersza"

    _wycofaj(cfg, conn, wynik.faktura_zakupu_id, data="2026-11-03")

    assert _rzad(conn, "SELECT kol8_opis FROM kpir_wpis WHERE storno_faktury_zakupu_id IS NOT NULL") == [
        (f"Storno wpisu Lp. {zakup_lp} z 2026: dostawa wycofana",)
    ]
