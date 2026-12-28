"""Paczka miesiąca, zakupy: grupy pozycji, kwoty z usługi księgowania, odczyt bez zapisu i zgodność z problemem miesiąca.

Kwoty oczekiwane liczone ręcznie w komentarzach przy asercjach. Każdy test czyta gotową paczkę przez usługę albo adapter,
tę samą drogą co okno i strona. Id faktur są jawne, bo klucz pozycji to `zakup:<id>`. Wydajność mierzy liczba porcji
i liczba wykonań usługi, nie zegar."""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from eliczydlo.bledy import BazaError, BladProgramuError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import reguly as kpir_reguly
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import paczka as uslugi_paczka
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.propozycje import model as propozycje_model
from eliczydlo.uslugi.propozycje import zakupy as uslugi_zakupy
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_ksef_pull import CONFIG_TOML, _auth_handlers, _fa3_xml, _meta
from tests.test_rejestr_vat_model import plik_xml_zakupu
from tests.web.mapa_pokrycia import PODGLADY_W_PROBIE

NIP_A = "1112223344"
NIP_B = "2223334455"
NIP_C = "3334445566"
NIP_D = "4445556677"
OKRES = "2026-11"
PYTANIE_ZAMKNIETEGO = "Miesiąc faktury jest zamknięty. W którym miesiącu ująć koszt?"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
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


def _faktura(
    conn: sqlite3.Connection,
    *,
    id_: int,
    nr: str,
    nip: str,
    netto: str,
    data: str = "2026-11-05",
    waluta: str = "PLN",
    rodzaj: str = "VAT",
) -> int:
    """Faktura zakupu z KSeF gotowa do księgowania: XSD ok, niezaksięgowana, z plikiem XML i VAT 23 %."""
    vat = (Decimal(netto) * Decimal("0.23")).quantize(Decimal("0.01"))
    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, data_trwalego_zapisu,
            netto, vat, brutto, waluta, rodzaj_faktury, zrodlo, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, ?, ?, ?, ?, '1122003017', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ksef', 'zakup.xml', 'ok')
        """,
        (
            id_,
            f"KSEF-{nr}",
            f"FV/{nr}",
            nip,
            f"Dostawca {nip}",
            data,
            data,
            data,
            data,
            netto,
            str(vat),
            str(Decimal(netto) + vat),
            waluta,
            rodzaj,
        ),
    )
    conn.execute(
        "UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?",
        (plik_xml_zakupu(conn, f"zakup-{id_}"), id_),
    )
    conn.commit()
    return id_


def _historia(
    conn: sqlite3.Connection,
    *,
    id_: int,
    nip: str,
    netto: str,
    kolumna: str,
    odliczenie: str = "pelne",
) -> None:
    """Jedna zaksięgowana decyzja sprzedawcy w październiku: daje regule najwyższą kwotę i historię."""
    faktura_id = _faktura(conn, id_=id_, nr=f"H{id_}", nip=nip, netto=netto, data="2026-10-05")
    with transakcja(conn):
        kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac="2026-10", kolumna_kosztu=kolumna)
        rv_model.zasilanie_zakup(conn, faktura_id, prawo_do_odliczenia=odliczenie)


def _regula(conn: sqlite3.Connection, nip: str, kolumna: str, odliczenie: str = "pelne") -> None:
    kpir_reguly.wstaw_regule(conn, sprzedawca_nip=nip, kolumna_kosztu=kolumna, prawo_do_odliczenia=odliczenie)


def _pozycje(conn: sqlite3.Connection, cfg: Konfiguracja) -> dict[str, uslugi_paczka.PozycjaPaczki]:
    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())
    return {p.klucz: p for p in paczka.pozycje}


def _profil_ryczalt(conn: sqlite3.Connection) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _poz(
    klucz: str,
    *,
    grupa: str = "z_reguly",
    zalezy_od: tuple[str, ...] = (),
    operacja: str | None = uslugi_zakupy.OPERACJA,
    tytul: str | None = None,
) -> propozycje_model.PozycjaPaczki:
    """Pozycja zbudowana ręcznie, żeby sprawdzić zależności bez faktur w bazie."""
    return propozycje_model.PozycjaPaczki(
        klucz=klucz,
        rodzaj="zakup",
        grupa=grupa,  # type: ignore[arg-type]
        tytul=tytul or f"Pozycja {klucz}",
        podstawa="test",
        operacja=operacja,
        argumenty=(("faktura_id", klucz), ("miesiac", OKRES), ("kolumna", "15")),
        odcisk_danych=klucz,
        zalezy_od=zalezy_od,
        skutek=None,
        pytanie=None,
        warianty=(),
        powody=(),
        uwaga="",
        regula_id=None,
        kod="",
    )


def _zbierz_zwraca(monkeypatch: pytest.MonkeyPatch, pozycje: tuple[propozycje_model.PozycjaPaczki, ...]) -> None:
    monkeypatch.setattr(uslugi_zakupy, "zbierz", lambda cfg, conn, okres, decyzje, wczesniejsze: pozycje)


def _wykonaj_zapisuje_wywolania(
    monkeypatch: pytest.MonkeyPatch, wywolania: list[str], *, odmowa: str | None = None, blad: Exception | None = None
) -> None:
    """Zamiast zapisu usługa zapisuje kolejność wywołań; `odmowa` i `blad` podają klucz, który ma się nie udać."""

    def wykonaj(cfg, conn, *, kontekst, operacja, argumenty):
        klucz = argumenty["faktura_id"]
        wywolania.append(klucz)
        if blad is not None and klucz == odmowa:
            raise blad
        if odmowa is not None and klucz == odmowa:
            raise BladProgramuError("Odmowa testowa.", kod="test.odmowa")
        return propozycje_model.Skutek(koszt=Decimal("1.00"), vat_odliczony=None, zaplata=None, zdania=())

    monkeypatch.setattr(uslugi_zakupy, "wykonaj", wykonaj)


def test_grupy_i_kwoty_z_jednej_paczki(conn, cfg):
    oznacz_profil_vat(conn)
    # NIP A: reguła kolumna 15, najwyższa dotąd 120,00. Faktura 100,00 mieści się pod nią → z_reguly.
    _historia(conn, id_=901, nip=NIP_A, netto="120.00", kolumna="15")
    _regula(conn, NIP_A, "15")
    _faktura(conn, id_=41, nr="41", nip=NIP_A, netto="100.00")
    # NIP B: reguła kolumna 12, najwyższa dotąd 1 050,00. Faktura 4 200,00 jest 4 razy większa → do_sprawdzenia.
    _historia(conn, id_=902, nip=NIP_B, netto="1050.00", kolumna="12")
    _regula(conn, NIP_B, "12")
    _faktura(conn, id_=42, nr="42", nip=NIP_B, netto="4200.00")
    # NIP C: bez reguły i bez historii, pierwsza faktura → pytanie o rodzaj wydatku.
    _faktura(conn, id_=43, nr="43", nip=NIP_C, netto="500.00")
    # NIP D: w EUR bez kursu NBP → zablokowana.
    _faktura(conn, id_=44, nr="44", nip=NIP_D, netto="200.00", waluta="EUR")

    pozycje = _pozycje(conn, cfg)

    assert pozycje["zakup:41"].grupa == "z_reguly"
    assert pozycje["zakup:42"].grupa == "do_sprawdzenia"
    assert "Kwota 4 razy większa niż najwyższa dotąd" in pozycje["zakup:42"].uwaga
    assert pozycje["zakup:43"].grupa == "pytanie"
    assert pozycje["zakup:44"].grupa == "zablokowana"
    # Koszt i VAT z usługi księgowania: pełne odliczenie daje koszt netto i VAT w rejestrze.
    assert pozycje["zakup:41"].skutek is not None
    assert pozycje["zakup:41"].skutek.koszt == Decimal("100.00")
    assert pozycje["zakup:41"].skutek.vat_odliczony == Decimal("23.00")
    assert pozycje["zakup:42"].skutek is not None
    assert pozycje["zakup:42"].skutek.koszt == Decimal("4200.00")
    assert pozycje["zakup:42"].skutek.vat_odliczony == Decimal("966.00")
    assert uslugi_paczka.liczba_do_przyjecia(cfg, conn, OKRES) == 2


def test_odczyty_podgladu_nie_zapisuja_i_daja_ten_sam_kod(conn, cfg, tmp_path: Path):
    oznacz_profil_vat(conn)
    # Reguła bez historii: pozycja jest do sprawdzenia, a jej skutek liczy się w próbie.
    _regula(conn, NIP_A, "15")
    _faktura(conn, id_=41, nr="41", nip=NIP_A, netto="100.00")
    przed = list(conn.iterdump())

    for nazwa in sorted(PODGLADY_W_PROBIE):
        adapter = getattr(klienci_polecenia, nazwa)
        pierwszy = adapter(cfg, conn, OKRES, kontekst=kontekst_testowy())
        drugi = adapter(cfg, conn, OKRES, kontekst=kontekst_testowy())
        assert pierwszy.paczka.kod == drugi.paczka.kod

    assert list(conn.iterdump()) == przed
    assert list(tmp_path.joinpath("eksport").rglob("*")) == []

    # Po usunięciu reguły (historii nie ma) ta sama faktura staje się pytaniem.
    kpir_reguly.usun_regule(conn, kpir_reguly.reguly(conn)[0].regula_id)
    assert _pozycje(conn, cfg)["zakup:41"].grupa == "pytanie"


def test_stan_miesiaca_i_paczka_licza_te_same_faktury(conn, cfg):
    oznacz_profil_vat(conn)
    ids = [_faktura(conn, id_=51 + i, nr=f"5{i}", nip=NIP_A, netto="100.00") for i in range(4)]
    numery = {
        conn.execute("SELECT numer_faktury FROM faktura_zakupu WHERE id = ?", (i,)).fetchone()[0] for i in ids
    }

    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())
    stan = uslugi_rozliczenie.stan_miesiaca(cfg, conn, OKRES)

    assert {p.klucz for p in paczka.pozycje} == {f"zakup:{i}" for i in ids}
    problemy = [p for p in stan.problemy if p.kod == "zakup_niezaksiegowany"]
    assert len(problemy) == 4
    assert {p.numer_dokumentu for p in problemy} == numery


def test_podatnik_zwolniony_z_vat_nie_odlicza_vat(conn, cfg):
    oznacz_profil_vat(conn, status_vat="zwolniony")
    # Historia: najwyższa kwota 600,00, prawo brak. Zakup 500,00 netto + VAT 115,00 mieści się pod nią.
    _historia(conn, id_=961, nip=NIP_A, netto="600.00", kolumna="15", odliczenie="brak")
    _regula(conn, NIP_A, "15", odliczenie="brak")
    _faktura(conn, id_=61, nr="61", nip=NIP_A, netto="500.00")

    pozycja = _pozycje(conn, cfg)["zakup:61"]

    assert pozycja.grupa == "z_reguly"
    # Brak prawa do odliczenia: cały VAT idzie do kosztu, w rejestrze nic nie odliczonego.
    assert pozycja.skutek is not None
    assert pozycja.skutek.koszt == Decimal("615.00")
    assert pozycja.skutek.vat_odliczony == Decimal("0.00")


@pytest.mark.parametrize("rodzaj", ["KOR", "KOR_ZAL", "KOR_ROZ"])
def test_korekta_z_ksef_trafia_do_pytania_z_oknem(conn, cfg, tmp_path, rodzaj):
    oznacz_profil_vat(conn)
    _historia(conn, id_=971, nip=NIP_A, netto="500.00", kolumna="15")
    _regula(conn, NIP_A, "15")
    meta = _meta(f"KSEF-KOR-{rodzaj}", f"FV/KOR/{rodzaj}", NIP_A, "2026-11-09T00:00:00+00:00")
    meta.update(
        {
            "issueDate": "2026-11-05",
            "invoicingDate": "2026-11-05T10:00:00+00:00",
            "acquisitionDate": "2026-11-05T10:00:05+00:00",
            "invoiceType": {"KOR": "Kor", "KOR_ZAL": "KorZal", "KOR_ROZ": "KorRoz"}[rodzaj],
            "netAmount": -100.0,
            "vatAmount": -23.0,
            "grossAmount": -123.0,
            "currency": "PLN",
        }
    )
    # Atrapa korekty: kwoty ujemne w XML (typ TKwotowy dopuszcza znak minus), rodzaj KOR w RodzajFaktury.
    xml = (
        _fa3_xml(NIP_A, f"FV/KOR/{rodzaj}")
        .replace(b"<RodzajFaktury>VAT</RodzajFaktury>", b"<RodzajFaktury>KOR</RodzajFaktury>")
        .replace(b"<P_11>100.00</P_11>", b"<P_11>-100.00</P_11>")
        .replace(b"<P_13_1>100.00</P_13_1>", b"<P_13_1>-100.00</P_13_1>")
        .replace(b"<P_14_1>23.00</P_14_1>", b"<P_14_1>-23.00</P_14_1>")
        .replace(b"<P_15>123.00</P_15>", b"<P_15>-123.00</P_15>")
    )
    (tmp_path / "config.toml").write_text(CONFIG_TOML, encoding="utf-8")
    cfg_ksef = core_config.wczytaj(tmp_path)

    def ksef(request: httpx.Request) -> httpx.Response:
        odpowiedz = _auth_handlers(request)
        if odpowiedz is not None:
            return odpowiedz
        if request.url.path.endswith("/invoices/query/metadata"):
            return httpx.Response(
                200,
                json={
                    "hasMore": False,
                    "isTruncated": False,
                    "permanentStorageHwmDate": "2026-11-09T00:00:00+00:00",
                    "invoices": [meta],
                },
            )
        if request.url.path.endswith(f"/invoices/ksef/{meta['ksefNumber']}"):
            hash_b64 = base64.b64encode(hashlib.sha256(xml).digest()).decode()
            return httpx.Response(
                200, content=xml, headers={"content-type": "application/xml", "x-ms-meta-hash": hash_b64}
            )
        raise AssertionError(f"nieoczekiwane wywołanie: {request.method} {request.url}")

    ksef_pull.pull(
        cfg_ksef,
        conn,
        srodowisko="test",
        client=httpx.Client(transport=httpx.MockTransport(ksef)),
        kursy_client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))),
    )

    faktura_id, rodzaj_w_bazie, xsd = conn.execute(
        "SELECT id, rodzaj_faktury, status_walidacji_xsd FROM faktura_zakupu WHERE nr_ksef = ?",
        (meta["ksefNumber"],),
    ).fetchone()
    # XSD przepuszcza ujemne netto i VAT korekty; bez tego faktura nie trafiłaby do paczki (mozna_zaksiegowac).
    assert xsd == "ok"
    assert rodzaj_w_bazie == rodzaj
    pozycja = _pozycje(conn, cfg)[f"zakup:{faktura_id}"]
    assert pozycja.grupa == "pytanie"
    assert pozycja.warianty[0].otworz == "faktury_zakup"
    assert uslugi_paczka.liczba_do_przyjecia(cfg, conn, OKRES) == 0


def test_kolumna_15_powyzej_progu_srodka_wymaga_sprawdzenia(conn, cfg):
    oznacz_profil_vat(conn)
    # Dostawca A: reguła kolumna 15, najwyższa dotąd 15 000,00. Zakup 12 000,00 jest powyżej progu 10 000 zł.
    _historia(conn, id_=972, nip=NIP_A, netto="15000.00", kolumna="15")
    _regula(conn, NIP_A, "15")
    _faktura(conn, id_=71, nr="71", nip=NIP_A, netto="12000.00")
    # Dostawca B: ten sam zakup w kolumnie 12 — próg dotyczy tylko kolumny 15.
    _historia(conn, id_=973, nip=NIP_B, netto="15000.00", kolumna="12")
    _regula(conn, NIP_B, "12")
    _faktura(conn, id_=72, nr="72", nip=NIP_B, netto="12000.00")

    pozycje = _pozycje(conn, cfg)

    assert pozycje["zakup:71"].grupa == "do_sprawdzenia"
    assert "Powyżej 10 000 zł. Jeśli to sprzęt na dłużej niż rok, wybierz Samochód albo sprzęt." in (
        pozycje["zakup:71"].uwaga
    )
    assert pozycje["zakup:72"].grupa == "z_reguly"
    assert pozycje["zakup:72"].skutek is not None
    assert pozycje["zakup:72"].skutek.koszt == Decimal("12000.00")


def test_ryczalt_nie_wchodzi_do_paczki_i_mowi_o_tym(conn, cfg):
    _profil_ryczalt(conn)
    _faktura(conn, id_=81, nr="81", nip=NIP_A, netto="100.00")

    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())

    assert paczka.pozycje == ()
    assert paczka.komunikat != ""


def test_ryczalt_bez_faktur_ma_pusty_komunikat(conn, cfg):
    _profil_ryczalt(conn)

    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())

    assert paczka.pozycje == ()
    assert paczka.komunikat == ""


def test_zaliczki_zal_i_roz_zawsze_do_pytania(conn, cfg):
    oznacz_profil_vat(conn)
    _historia(conn, id_=981, nip=NIP_A, netto="5000.00", kolumna="15")
    _regula(conn, NIP_A, "15")
    _faktura(conn, id_=91, nr="91", nip=NIP_A, netto="1000.00", rodzaj="ZAL")
    _faktura(conn, id_=92, nr="92", nip=NIP_A, netto="3000.00", rodzaj="ROZ")

    pozycje = _pozycje(conn, cfg)

    for klucz in ("zakup:91", "zakup:92"):
        assert pozycje[klucz].grupa == "pytanie"
        assert pozycje[klucz].warianty[0].otworz == "faktury_zakup"
    assert uslugi_paczka.liczba_do_przyjecia(cfg, conn, OKRES) == 0


def test_paczka_600_zakupow_idzie_porcjami_po_100(conn, cfg, monkeypatch):
    """Wydajność mierzona porcjami, nie zegarem: 600 zakupów to sześć porcji po sto, każda z własnymi wykonaniami."""
    oznacz_profil_vat(conn)
    _historia(conn, id_=990, nip=NIP_A, netto="100.00", kolumna="15")
    _regula(conn, NIP_A, "15")
    for i in range(600):
        _faktura(conn, id_=1000 + i, nr=f"6{i:03d}", nip=NIP_A, netto="100.00")

    rozmiary: list[int] = []
    oryginal = uslugi_paczka._skutki_w_probie

    def licz(cfg_, conn_, kontekst_, porcja, paczka):
        rozmiary.append(len(porcja))
        return oryginal(cfg_, conn_, kontekst_, porcja, paczka)

    monkeypatch.setattr(uslugi_paczka, "_skutki_w_probie", licz)
    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())

    assert len(paczka.pozycje) == 600
    assert rozmiary == [100] * 6
    assert all(p.skutek is not None for p in paczka.pozycje)


def test_zaleznosci_wykonuja_sie_przed_pozycja_raz_kazda(cfg, conn, monkeypatch):
    """A zależy od B, B od C, D od B. Każde wykonanie idzie po swoich zależnościach, a pozycja niepowiązana nie wpływa."""
    _zbierz_zwraca(
        monkeypatch,
        (
            _poz("A", zalezy_od=("B",)),
            _poz("B", zalezy_od=("C",)),
            _poz("C"),
            _poz("D", zalezy_od=("B",)),
        ),
    )
    wywolania: list[str] = []
    _wykonaj_zapisuje_wywolania(monkeypatch, wywolania)

    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())

    assert wywolania == ["C", "B", "A", "C", "B", "C", "C", "B", "D"]
    assert all(p.skutek is not None for p in paczka.pozycje)


def test_zaleznosc_od_pytania_blokuje_pozycje_bez_wykonania(cfg, conn, monkeypatch):
    pytanie = _poz("P", grupa="pytanie", operacja=None, tytul="Faktura P, Dostawca")
    _zbierz_zwraca(monkeypatch, (pytanie, _poz("A", zalezy_od=("P",)), _poz("B")))
    wywolania: list[str] = []
    _wykonaj_zapisuje_wywolania(monkeypatch, wywolania)

    paczka = {p.klucz: p for p in uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy()).pozycje}

    assert wywolania == ["B"]
    assert paczka["A"].grupa == "zablokowana"
    assert paczka["A"].operacja is None
    assert paczka["A"].skutek is None
    assert paczka["A"].uwaga == "Najpierw rozstrzygnij: Faktura P, Dostawca"
    assert paczka["B"].skutek is not None


def test_odmowa_zmienia_pozycje_na_zablokowana_a_reszta_liczy_sie(cfg, conn, monkeypatch):
    _zbierz_zwraca(monkeypatch, (_poz("A"), _poz("B")))
    wywolania: list[str] = []
    _wykonaj_zapisuje_wywolania(monkeypatch, wywolania, odmowa="A")

    paczka = {p.klucz: p for p in uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy()).pozycje}

    assert paczka["A"].grupa == "zablokowana"
    assert paczka["A"].pytanie == "Odmowa testowa."
    assert paczka["A"].operacja is None
    assert paczka["A"].skutek is None
    assert paczka["B"].grupa == "z_reguly"
    assert paczka["B"].skutek is not None


def test_blad_bazy_nie_jest_odmowa_tylko_leci_dalej(cfg, conn, monkeypatch):
    _zbierz_zwraca(monkeypatch, (_poz("A"),))
    _wykonaj_zapisuje_wywolania(monkeypatch, [], odmowa="A", blad=BazaError("Test bazy.", kod="test.baza"))

    with pytest.raises(BazaError):
        uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())


def test_lancuch_zaleznosci_bierze_kazda_pozycje_raz_w_kolejnosci_wykonania():
    """Romb: A → B, A → C, B → D, C → D. D wypada przed B i C, każda z nich raz, A nie wchodzi do własnego łańcucha."""
    paczka = {
        "A": _poz("A", zalezy_od=("B", "C")),
        "B": _poz("B", zalezy_od=("D",)),
        "C": _poz("C", zalezy_od=("D",)),
        "D": _poz("D"),
    }

    lancuch = propozycje_model.lancuch_zaleznosci(paczka["A"], paczka)

    assert [p.klucz for p in lancuch] == ["D", "B", "C"]


def test_lancuch_zaleznosci_bez_pozycji_w_paczce_to_blad():
    paczka = {"A": _poz("A", zalezy_od=("X",))}

    with pytest.raises(BladProgramuError) as blad:
        propozycje_model.lancuch_zaleznosci(paczka["A"], paczka)

    assert blad.value.kod == "paczka.zaleznosc_brak"


def test_zamkniety_miesiac_przesuwa_zakup_do_pytania_o_miesiac(conn, cfg):
    oznacz_profil_vat(conn)
    _historia(conn, id_=1101, nip=NIP_A, netto="120.00", kolumna="15")
    # Miesiąc jest zamykany usługą, więc musi nie mieć otwartych rzeczy: jedyny wpis to zaksięgowana historia.
    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-10", kontekst=kontekst_testowy())
    assert kpir_zamkniecie.czy_zamkniety(conn, "2026-10") is True
    _faktura(conn, id_=1102, nr="1102", nip=NIP_C, netto="300.00", data="2026-10-20")

    zamkniety = uslugi_paczka.paczka_miesiaca(cfg, conn, "2026-10", kontekst=kontekst_testowy())
    pozycje = _pozycje(conn, cfg)

    assert zamkniety.zamkniety is True
    assert zamkniety.pozycje == ()
    assert pozycje["zakup:1102"].grupa == "pytanie"
    assert pozycje["zakup:1102"].pytanie == PYTANIE_ZAMKNIETEGO


def test_zakup_z_zamknietego_roku_jest_zablokowany_z_droga_korekty(cfg, conn, monkeypatch):
    """Rok 2026 zamknięty: paczka 2027-01 pokazuje zakup z roku 2026 jako zablokowany i mówi, co zrobić.

    Zamknięcie miesięcy i roku stoi tu atrapą, bo domknięcie roku wymaga remanentu końcowego i zamknięcia
    wszystkich miesięcy od stycznia; to sprawdzają testy `kpir_zamkniecie_roku`. Liczy się tu wybór miesiąca
    i treść odmowy."""
    monkeypatch.setattr(zamkniecie_okresu, "czy_miesiac_zamkniety", lambda cfg_, conn_, miesiac: miesiac.startswith("2026-"))
    monkeypatch.setattr(kpir_zamkniecie_roku, "czy_rok_zamkniety", lambda conn_, rok: rok == 2026)
    oznacz_profil_vat(conn)
    _faktura(conn, id_=1201, nr="1201", nip=NIP_A, netto="300.00", data="2026-11-05")

    pozycja = _pozycje_okresu(conn, cfg, "2027-01")["zakup:1201"]

    assert pozycja.grupa == "zablokowana"
    assert pozycja.uwaga == (
        "Rok 2026 jest zamknięty, więc otwarcie jego miesiąca nie zadziała. "
        "Koszt tej faktury zostaje do ujęcia tylko przez korektę."
    )
    assert pozycja.operacja is None


def _pozycje_okresu(conn: sqlite3.Connection, cfg: Konfiguracja, okres: str) -> dict[str, uslugi_paczka.PozycjaPaczki]:
    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, okres, kontekst=kontekst_testowy())
    return {p.klucz: p for p in paczka.pozycje}
