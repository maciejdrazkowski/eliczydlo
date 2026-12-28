"""Korekta i zaliczka zakupu z KSeF w KPiR (JDG) i w księgach (spółka z o.o.): rodzaj w pisowni programu.

Faktury wchodzą przez `ksef pull` na atrapie KSeF (XML FA(3) z `buduj_fa3`), potem księguje je `uslugi.kpir`
albo `uslugi.ksiegi_dokumenty`. Problemy miesiąca sprawdza `uslugi.rozliczenie.stan_miesiaca`.

Liczby policzone ręcznie, nie funkcjami testowanymi:
- JDG, faktura zakupu z 12.10.2026: netto 10 000,00 zł, VAT 2 300,00 zł (koszt 10 000,00 w 2026-10, K_43 = 2 300,00).
- JDG, korekta z 30.11.2026, otrzymana 1.12.2026: netto -1 000,00 zł, VAT -230,00 zł.
  Przyczyna `pozostale` (koszt w miesiącu otrzymania 2026-12): kol. 15 korekty 0,00, kol. 11 (przychód) 1 000,00,
  K_43 = -230,00. Przyczyna `blad_rachunkowy` (koszt w miesiącu pierwotnym 2026-10): kol. 15 korekty -1 000,00 w 2026-10,
  kol. 11 0,00, K_43 = -230,00.
- zaliczka z 12.10.2026: 1230,00 zł brutto = 1000,00 netto + 230,00 VAT. KPiR bierze ją jak zwykły zakup w 2026-10:
  kol. 15 1000,00, K_43 = 230,00.
- korekta zaliczki z 30.11.2026, otrzymana 1.12.2026: zaliczka 1230,00 -> 615,00 zł brutto, czyli różnica -500,00 zł
  netto i -115,00 zł VAT. Przyczyna `pozostale` w 2026-12, bez innych kosztów tego miesiąca: kol. 15 0,00, kol. 11 500,00
  (nadwyżka ponad koszty miesiąca to przychód, art. 22 ust. 7d PIT), K_43 = -115,00.
- spółka, zaliczka 1230,00 zł brutto z kontem zaliczek 240: saldo 240 = 1000,00, saldo 222 = 230,00, zapisu na 402 brak.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
import re

import httpx

from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, DaneKorekty, DaneZaliczki, Podmiot, PozycjaFaktury
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.web.podsumowania_zadan import podsumuj
from tests.conftest import kontekst_testowy, oznacz_podmiot, wstaw_rachunek_wlasny_domyslny
from tests.test_ksef_pull import CONFIG_TOML, _klient_faktur, _meta, _pull, _skrot_naglowka
from tests.test_uslugi_rozliczenie_spolka import _zaloz_spolke

_MIGRACJA_0488 = (
    Path(eliczydlo.__file__).resolve().parent / "core" / "migrations" / "0488_rodzaj_faktury_zakupu_z_ksef.sql"
)
_HWM = "2026-12-02T00:00:00+00:00"
_NIP_FIRMY = "1122003017"
_NIP_DOSTAWCY = "1112223344"
_KSEF_FV = "1112223344-20261012-AAAAAAAAAAAA-01"
_KSEF_KOR = "1112223344-20261130-BBBBBBBBBBBB-02"
_KSEF_ZAL = "1112223344-20261012-CCCCCCCCCCCC-03"
_KSEF_KOR_ZAL = "1112223344-20261130-DDDDDDDDDDDD-04"
_KSEF_SRODEK = "1112223344-20261210-EEEEEEEEEEEE-05"
_KSEF_KOR_SRODEK = "1112223344-20261228-FFFFFFFFFFFF-06"


@pytest.fixture
def cfg(tmp_path):
    """JDG (KPiR) na konfiguracji pobierania z `test_ksef_pull`, z jawną formą prawną."""
    toml = CONFIG_TOML.replace(f'nip = "{_NIP_FIRMY}"', f'nip = "{_NIP_FIRMY}"\nforma_prawna = "jdg"', 1)
    (tmp_path / "config.toml").write_text(toml, encoding="utf-8")
    return core_config.wczytaj(tmp_path)


@pytest.fixture
def spolka(tmp_path):
    """Spółka z o.o. z okresem obrotowym 2026, planem kont i kartoteką, jak w `test_uslugi_rozliczenie_spolka`."""
    yield from _zaloz_spolke(tmp_path, "miesieczna")


def _podmiot(nip: str, nazwa: str) -> Podmiot:
    return Podmiot(nip=nip, nazwa=nazwa, adres_l1="ul. Testowa 1", adres_l2="00-001 Testowo")


def _pozycja(cena: str) -> PozycjaFaktury:
    return PozycjaFaktury(nazwa="Usługa doradcza", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal(cena), stawka_vat="23")


def _dane(numer: str, data: date, **zmiany) -> DaneFaktury:
    """Wspólna część faktur zakupu z atrapy KSeF: dostawca wystawia, firma jest nabywcą."""
    baza = dict(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=data,
        data_sprzedazy=data,
        miejsce_wystawienia="Testowo",
        sprzedawca=_podmiot(_NIP_DOSTAWCY, "Dostawca Testowy"),
        nabywca=_podmiot(_NIP_FIRMY, "kowalski.example"),
        tryb_vat="vat",
        pozycje=(_pozycja("10000.00"),),
    )
    baza.update(zmiany)
    return DaneFaktury(**baza)


def _xml_faktury_zakupu(numer: str, data: date) -> bytes:
    return buduj_fa3(_dane(numer, data))


def _xml_korekty_zakupu(numer: str, data: date) -> bytes:
    """Korekta FV: stan przed (10 000,00) i po (9 000,00) netto, różnica -1 000,00 zł netto. Brutto korygowanej 12 300,00 zł."""
    przed = _pozycja("10000.00")
    return buduj_fa3(
        _dane(
            numer, data,
            pozycje=(replace(przed, stan_przed=True), replace(przed, cena_netto=Decimal("9000.00"))),
            korekta=DaneKorekty(
                przyczyna="Błąd w cenie usługi",
                typ=2,
                data_wystawienia_korygowanej=date(2026, 10, 12),
                numer_korygowanej="FV/2026/10",
                nr_ksef_korygowanej=_KSEF_FV,
                kwota_przed=Decimal("12300.00"),
            ),
        )
    )


def _xml_srodka_zakupu(numer: str, data: date) -> bytes:
    """Zakup środka trwałego 20 000,00 zł netto, VAT 4 600,00 zł (23 %), zaksięgowany jako środek powyżej progu."""
    return buduj_fa3(_dane(numer, data, pozycje=(_pozycja("20000.00"),)))


def _xml_korekty_srodka(numer: str, data: date) -> bytes:
    """Korekta środka: 20 000,00 -> 15 000,00 netto, czyli -5 000,00 zł netto i -1 150,00 zł VAT.
    Brutto korygowanej 24 600,00 zł. Ręcznie: 5 000 x 23 % = 1 150."""
    przed = _pozycja("20000.00")
    return buduj_fa3(
        _dane(
            numer, data,
            pozycje=(replace(przed, stan_przed=True), replace(przed, cena_netto=Decimal("15000.00"))),
            korekta=DaneKorekty(
                przyczyna="Zmiana wartości środka",
                typ=2,
                data_wystawienia_korygowanej=date(2026, 12, 10),
                numer_korygowanej="FV/2026/12",
                nr_ksef_korygowanej=_KSEF_SRODEK,
                kwota_przed=Decimal("24600.00"),
            ),
        )
    )


def _xml_zaliczki_zakupu(numer: str) -> bytes:
    """Zaliczka 1230,00 zł brutto (1000,00 netto, 23 %) z 12.10.2026, FA(3) rodzaju ZAL."""
    return buduj_fa3(
        _dane(
            numer, date(2026, 10, 12),
            pozycje=(_pozycja("1000.00"),),
            zaliczka=DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 10, 12)),
        )
    )


def _xml_korekty_zaliczki_zakupu(numer: str) -> bytes:
    """Korekta zaliczki 1230,00 -> 615,00 zł brutto z 30.11.2026: różnica -500,00 netto i -115,00 VAT."""
    zamowienie = _pozycja("1000.00")
    przed = DaneZaliczki(kwota_zaplaty=Decimal("1230.00"), stawka="23", data_otrzymania=date(2026, 10, 12))
    po = DaneZaliczki(kwota_zaplaty=Decimal("615.00"), stawka="23", data_otrzymania=date(2026, 10, 12))
    return buduj_fa3(
        _dane(
            numer, date(2026, 11, 30),
            data_sprzedazy=date(2026, 10, 12),
            pozycje=(replace(zamowienie, stan_przed=True), zamowienie),
            zaliczka=po,
            korekta=DaneKorekty(
                przyczyna="Zmiana wysokosci zaliczki",
                typ=2,
                data_wystawienia_korygowanej=date(2026, 10, 12),
                numer_korygowanej="ZAL/2026/10",
                nr_ksef_korygowanej=_KSEF_ZAL,
                rodzaj_korygowanej="ZAL",
                zaliczka_przed=przed,
            ),
        )
    )


def _meta_faktury(nr_ksef: str, numer: str, data: str, typ: str, netto: float, vat: float, brutto: float) -> dict:
    meta = _meta(nr_ksef, numer, _NIP_DOSTAWCY, f"{data}T10:00:00+00:00")
    meta.update(
        issueDate=data,
        invoicingDate=f"{data}T10:00:00+00:00",
        acquisitionDate=f"{data}T10:00:05+00:00",
        netAmount=netto,
        vatAmount=vat,
        grossAmount=brutto,
        invoiceType=typ,
    )
    return meta


def _pobierz(cfg, pary: list[tuple[dict, bytes]]) -> list[str]:
    """Pobranie faktur z KSeF na atrapie. Zwraca numery KSeF wstawione do bazy."""
    client = _klient_faktur(
        [meta for meta, _ in pary],
        _HWM,
        {meta["ksefNumber"]: (xml, _skrot_naglowka(xml)) for meta, xml in pary},
        [],
    )
    wynik = _pull(cfg, srodowisko="test", client=client)
    assert wynik.kwarantanna == []
    return wynik.nowe


def _pobierz_faktury(cfg) -> None:
    xml_fv = _xml_faktury_zakupu("FV/2026/10", date(2026, 10, 12))
    xml_kor = _xml_korekty_zakupu("FK/2026/11", date(2026, 11, 30))
    meta_fv = _meta_faktury(_KSEF_FV, "FV/2026/10", "2026-10-12", "Vat", 10000.0, 2300.0, 12300.0)
    meta_kor = _meta_faktury(_KSEF_KOR, "FK/2026/11", "2026-11-30", "Kor", -1000.0, -230.0, -1230.0)
    meta_kor["acquisitionDate"] = "2026-12-01T10:00:05+00:00"
    meta_kor["invoicingDate"] = "2026-12-01T10:00:00+00:00"
    assert sorted(_pobierz(cfg, [(meta_fv, xml_fv), (meta_kor, xml_kor)])) == sorted([_KSEF_FV, _KSEF_KOR])


def _pobierz_zaliczki(cfg) -> None:
    """Zaliczka `Zal` i korekta zaliczki `KorZal` z KSeF. Ten sam pull działa w JDG i w spółce."""
    xml_zal = _xml_zaliczki_zakupu("ZAL/2026/10")
    xml_kor = _xml_korekty_zaliczki_zakupu("FK/2026/11")
    meta_zal = _meta_faktury(_KSEF_ZAL, "ZAL/2026/10", "2026-10-12", "Zal", 1000.0, 230.0, 1230.0)
    meta_kor = _meta_faktury(_KSEF_KOR_ZAL, "FK/2026/11", "2026-11-30", "KorZal", -500.0, -115.0, -615.0)
    meta_kor["acquisitionDate"] = "2026-12-01T10:00:05+00:00"
    meta_kor["invoicingDate"] = "2026-12-01T10:00:00+00:00"
    assert sorted(_pobierz(cfg, [(meta_zal, xml_zal), (meta_kor, xml_kor)])) == sorted([_KSEF_ZAL, _KSEF_KOR_ZAL])


def _przygotuj_ksiegi(cfg):
    conn = db.polacz(cfg.sciezka("baza_danych"))
    oznacz_podmiot(conn)
    wstaw_rachunek_wlasny_domyslny(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    return conn


def _id_faktury(conn, nr_ksef: str) -> int:
    return conn.execute("SELECT id FROM faktura_zakupu WHERE nr_ksef = ?", (nr_ksef,)).fetchone()[0]


def _rodzaj(conn, faktura_id: int) -> str:
    return conn.execute("SELECT rodzaj_faktury FROM faktura_zakupu WHERE id = ?", (faktura_id,)).fetchone()[0]


def _kpir(conn, wpis_id: int) -> tuple[Decimal, Decimal]:
    """(kol. 15 pozostałe wydatki, kol. 11 razem przychód). Zero bez znaku zapisuje się jako "0"."""
    kol15, kol11 = conn.execute(
        "SELECT kol15_pozostale_wydatki, kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (wpis_id,)
    ).fetchone()
    return Decimal(kol15), Decimal(kol11)


def _k_43(conn, faktura_id: int) -> Decimal:
    return Decimal(
        conn.execute("SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_id,)).fetchone()[0]
    )


def _obroty(conn, konto: str) -> tuple[Decimal, Decimal]:
    """(suma Wn, suma Ma) konta w złotych, z tabeli `zapis`."""
    wn, ma = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN strona = 'Wn' THEN kwota_grosze END), 0), "
        "COALESCE(SUM(CASE WHEN strona = 'Ma' THEN kwota_grosze END), 0) "
        "FROM zapis WHERE konto_numer = ?",
        (konto,),
    ).fetchone()
    return Decimal(wn) / 100, Decimal(ma) / 100


def _saldo(conn, konto: str) -> Decimal:
    wn, ma = _obroty(conn, konto)
    return wn - ma


def _problem(cfg, conn, okres: str, numer: str, kod: str):
    """Problem miesiąca z publicznej kontroli `stan_miesiaca` albo None, gdy go nie ma."""
    for problem in uslugi_rozliczenie.stan_miesiaca(cfg, conn, okres).problemy:
        if problem.kod == kod and problem.numer_dokumentu == numer:
            return problem
    return None


def _zadekretuj_zaliczke(cfg, conn, faktura_id: int, konto_zaliczek: str) -> None:
    uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zaliczka zakupu spółki"),
        faktura_id=faktura_id,
        konto_kosztu=None,
        konto_zaliczek=konto_zaliczek,
        termin=date(2026, 11, 15),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )


@pytest.mark.parametrize(
    "przyczyna, miesiac",
    [("pozostale", "2026-12"), ("blad_rachunkowy", "2026-10")],
)
def test_korekta_zaksiegowana_przed_poprawka_daje_problem_w_miesiacu_wpisu(cfg, przyczyna, miesiac):
    """Korekta zaksięgowana przed poprawką rodzaju (wiersz z pisownią API, wpis KPiR już jest) zgłasza problem w miesiącu
    wpisu. Problem nie blokuje zamknięcia i wysyłki. Rozwiązanie mówi, który miesiąc jest właściwy dla której przyczyny,
    i wprost, że program wpisu nie cofnie. Liczby jak w pliku: 1000,00 netto, VAT -230,00."""
    _pobierz_faktury(cfg)
    conn = _przygotuj_ksiegi(cfg)
    try:
        fv_id = _id_faktury(conn, _KSEF_FV)
        kor_id = _id_faktury(conn, _KSEF_KOR)
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup FV"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta"), miesiac=miesiac,
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty=przyczyna,
        )
        # Stan sprzed poprawki: rodzaj w pisowni z API, wpis KPiR już zapisany.
        conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'Kor' WHERE id = ?", (kor_id,))
        conn.commit()
        conn.executescript(_MIGRACJA_0488.read_text(encoding="utf-8"))

        problem = _problem(cfg, conn, miesiac, "FK/2026/11", "zakup_korekta_zly_rodzaj")

        assert problem is not None
        assert (problem.blokuje_zamkniecie, problem.blokuje_wysylke, problem.obchodzalna) == (False, False, False)
        assert f"miesiącu {miesiac}" in problem.rozwiazanie
        assert "art. 22 ust. 7c" in problem.rozwiazanie
        assert "art. 22 ust. 7d" in problem.rozwiazanie
        assert "nie cofnie" in problem.rozwiazanie
        inny = "2026-10" if miesiac == "2026-12" else "2026-12"
        assert _problem(cfg, conn, inny, "FK/2026/11", "zakup_korekta_zly_rodzaj") is None
    finally:
        conn.close()


def test_zaliczka_spolki_z_ksef_idzie_na_konto_zaliczek_a_problem_miesiaca_podaje_konto_zaliczek(spolka):
    """Spółka: zaliczka `Zal` z pull jest niezaksięgowana, więc kontrola miesiąca zgłasza ją z poleceniem. Polecenie
    podaje `--konto-zaliczek`, nie `--konto-kosztu`. Po zadekretowaniu z kontem 240 saldo 240 = 1000,00, saldo 222 = 230,00,
    na 402 zero, jeden wiersz rejestru VAT z K_43 = 230,00, a problem znika."""
    cfg, conn = spolka.cfg, spolka.conn
    _pobierz_zaliczki(cfg)
    zal_id = _id_faktury(conn, _KSEF_ZAL)
    assert _rodzaj(conn, zal_id) == "ZAL"

    problem = _problem(cfg, conn, "2026-10", "ZAL/2026/10", "zakup_niezaksiegowany")
    assert problem is not None
    assert "--konto-zaliczek" in problem.rozwiazanie
    assert "--konto-kosztu" not in problem.rozwiazanie

    _zadekretuj_zaliczke(cfg, conn, zal_id, konto_zaliczek="240")

    assert (_saldo(conn, "240"), _saldo(conn, "222"), _obroty(conn, "402")) == (
        Decimal("1000.00"), Decimal("230.00"), (Decimal("0"), Decimal("0")),
    )
    assert [Decimal(w[0]) for w in conn.execute(
        "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchall()] == [Decimal("230.00")]
    assert _problem(cfg, conn, "2026-10", "ZAL/2026/10", "zakup_niezaksiegowany") is None


def test_wyjscie_bez_xml_dla_zaliczki_podaje_konto_zaliczek(spolka):
    """Droga bez XML dla zaliczki (ZAL) każe podać `--konto-zaliczek`, nie `--konto-kosztu`. Funkcja opisuje drogę
    niezależnie od tego, czy XML jest: zaliczka nie ma dnia wykonania, więc jej koszt wiąże się z wystawieniem."""
    cfg, conn = spolka.cfg, spolka.conn
    _pobierz_zaliczki(cfg)
    zal_id = _id_faktury(conn, _KSEF_ZAL)
    zal = next(w for w in ksef_widok.faktury_zakupu_roku(conn, 2026) if w.id == zal_id)

    tekst = uslugi_ksiegi.wyjscie_bez_xml_zakupu(conn, zal)

    assert "--konto-zaliczek" in tekst
    assert "--konto-kosztu" not in tekst


def test_zaliczka_w_koszcie_spolki_znika_po_stornie_i_wraca_z_kontem_240(spolka):
    """Wiersz zaliczki zapisany przed migracją 0488 ma rodzaj `Zal` (pisownia API) i jest zadekretowany na koszt 402.
    Po migracji kontrola miesiąca zgłasza ten dekret z numerem i poleceniem storna oraz ponownego dekretu z `--konto-zaliczek`
    i `--proporcja` przy częściowym odliczeniu. Storno zeruje 402, 222 i 240, a ponowny dekret z kontem 240 daje
    240 = 1000,00, 222 = 230,00 i jeden wiersz rejestru VAT. Liczby ręcznie: 1000,00 netto, 230,00 VAT, 1230,00 brutto."""
    cfg, conn = spolka.cfg, spolka.conn
    _pobierz_zaliczki(cfg)
    zal_id = _id_faktury(conn, _KSEF_ZAL)
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'Zal' WHERE id = ?", (zal_id,))
    conn.commit()
    uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("zakup zaliczki w koszcie"),
        faktura_id=zal_id,
        konto_kosztu="402",
        termin=date(2026, 11, 15),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    assert (_saldo(conn, "402"), _saldo(conn, "222"), _saldo(conn, "240")) == (
        Decimal("1000.00"), Decimal("230.00"), Decimal("0"),
    )

    conn.executescript(_MIGRACJA_0488.read_text(encoding="utf-8"))
    dekret_id = conn.execute(
        "SELECT json_extract(dane_po, '$.dekret_id') FROM dziennik_zdarzen "
        "WHERE operacja = 'ksef_rodzaj_poprawiony' AND encja_id = ?",
        (zal_id,),
    ).fetchone()[0]
    assert dekret_id is not None

    problem = _problem(cfg, conn, "2026-10", "ZAL/2026/10", "zakup_zaliczka_w_koszcie")
    assert problem is not None
    assert (problem.blokuje_zamkniecie, problem.blokuje_wysylke, problem.obchodzalna) == (True, False, True)
    assert f"dekret {dekret_id}" in problem.opis
    assert "Stornuj dekret" in problem.rozwiazanie
    assert "--konto-zaliczek" in problem.rozwiazanie
    assert "--proporcja" in problem.rozwiazanie
    assert "--podstawa-czesciowego" in problem.rozwiazanie

    uslugi_ksiegi.stornuj_dekret(
        conn,
        kontekst=kontekst_testowy("storno zaliczki w koszcie"),
        dekret_id=dekret_id,
        data_zaksiegowania=date(2026, 10, 31),
        opis="zaliczka w koszcie",
    )
    assert (_saldo(conn, "402"), _saldo(conn, "222"), _saldo(conn, "240")) == (
        Decimal("0"), Decimal("0"), Decimal("0"),
    )
    assert _problem(cfg, conn, "2026-10", "ZAL/2026/10", "zakup_zaliczka_w_koszcie") is None

    _zadekretuj_zaliczke(cfg, conn, zal_id, konto_zaliczek="240")

    assert (_saldo(conn, "402"), _saldo(conn, "240"), _saldo(conn, "222")) == (
        Decimal("0"), Decimal("1000.00"), Decimal("230.00"),
    )
    assert [Decimal(w[0]) for w in conn.execute(
        "SELECT k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (zal_id,)
    ).fetchall()] == [Decimal("230.00")]


def test_korekta_zaliczki_w_koszcie_spolki_podpowiada_storno_bez_konta_zaliczek(spolka):
    """KOR_ZAL nie ma dekretu zaliczkowego, więc rozwiązanie to storno i droga ręczna. Nie wolno w nim `--konto-zaliczek`
    ani `--zaliczka`, a wiersz rejestru VAT zostaje po stornie: rozwiązanie mówi, że VAT nie wchodzi drugi raz."""
    cfg, conn = spolka.cfg, spolka.conn
    _pobierz_zaliczki(cfg)
    kor_id = _id_faktury(conn, _KSEF_KOR_ZAL)
    conn.execute("UPDATE faktura_zakupu SET rodzaj_faktury = 'KorZal' WHERE id = ?", (kor_id,))
    conn.commit()
    uslugi_ksiegi_dokumenty.zadekretuj_fakture_zakupu(
        cfg,
        conn,
        kontekst=kontekst_testowy("korekta zaliczki w koszcie"),
        faktura_id=kor_id,
        konto_kosztu="402",
        termin=date(2026, 12, 15),
        odliczenie="pelne",
        proporcja=None,
        srodek_trwaly=False,
    )
    conn.executescript(_MIGRACJA_0488.read_text(encoding="utf-8"))
    dekret_id, okres = conn.execute(
        "SELECT json_extract(z.dane_po, '$.dekret_id'), substr(d.data_operacji, 1, 7) FROM dziennik_zdarzen AS z "
        "JOIN dekret AS d ON d.id = json_extract(z.dane_po, '$.dekret_id') "
        "WHERE z.operacja = 'ksef_rodzaj_poprawiony' AND z.encja_id = ?",
        (kor_id,),
    ).fetchone()

    problem = _problem(cfg, conn, okres, "FK/2026/11", "zakup_zaliczka_w_koszcie")

    assert problem is not None
    assert f"dekret {dekret_id}" in problem.opis
    assert "Stornuj dekret" in problem.rozwiazanie
    assert "Droga ręczna" in problem.rozwiazanie
    assert "drugi raz" in problem.rozwiazanie
    assert "--konto-zaliczek" not in problem.rozwiazanie
    assert "--zaliczka" not in problem.rozwiazanie


def test_korekta_zaliczki_spolki_z_ksef_jest_odmowa_bez_zmiany_sald(spolka):
    """Korekta zaliczki `KorZal` -500,00 zł netto w spółce odmawia kodem `ksiegi.zakup_korekta_zaliczki_nieobslugiwana`.
    Salda 240 i 222 zostają takie jak po zaliczce: 1000,00 i 230,00, na 402 zero."""
    cfg, conn = spolka.cfg, spolka.conn
    _pobierz_zaliczki(cfg)
    zal_id = _id_faktury(conn, _KSEF_ZAL)
    kor_id = _id_faktury(conn, _KSEF_KOR_ZAL)
    _zadekretuj_zaliczke(cfg, conn, zal_id, konto_zaliczek="240")

    with pytest.raises(KsiegiError) as blad:
        _zadekretuj_zaliczke(cfg, conn, kor_id, konto_zaliczek="240")

    assert blad.value.kod == "ksiegi.zakup_korekta_zaliczki_nieobslugiwana"
    assert (_saldo(conn, "240"), _saldo(conn, "222"), _obroty(conn, "402")) == (
        Decimal("1000.00"), Decimal("230.00"), (Decimal("0"), Decimal("0")),
    )


def test_rozwiazanie_zaliczki_w_koszcie_zalezy_od_rodzaju_i_waluty(spolka):
    """Tekst rozwiązania dla dekretu zaliczki w kosztach. ZAL: ponowny dekret z `--konto-zaliczek` i odliczeniem częściowym
    z `--proporcja` i `--podstawa-czesciowego`. KOR_ZAL: storno i droga ręczna, bez ponownego dekretu. Zaliczka w walucie
    obcej: program jej nie zadekretuje na konto zaliczek, więc tekst nie każe stornować."""
    tekst_zal = uslugi_rozliczenie._rozwiazanie_zaliczki_w_koszcie(
        spolka.conn, faktura_id=5, rodzaj="ZAL", waluta="PLN", dekret_id=7
    )
    assert "--konto-zaliczek" in tekst_zal
    assert "--proporcja" in tekst_zal
    assert "--podstawa-czesciowego" in tekst_zal
    assert "--zaliczka 5" in tekst_zal

    tekst_kor = uslugi_rozliczenie._rozwiazanie_zaliczki_w_koszcie(
        spolka.conn, faktura_id=5, rodzaj="KOR_ZAL", waluta="PLN", dekret_id=7
    )
    assert "Stornuj dekret: `ksiegi dekret storno --dekret 7" in tekst_kor
    assert "--konto-zaliczek" not in tekst_kor
    assert "--zaliczka" not in tekst_kor
    assert "drugi raz" in tekst_kor

    tekst_eur = uslugi_rozliczenie._rozwiazanie_zaliczki_w_koszcie(
        spolka.conn, faktura_id=5, rodzaj="ZAL", waluta="EUR", dekret_id=7
    )
    assert "Stornuj" not in tekst_eur
    assert "w walucie obcej" in tekst_eur


def test_zaliczka_w_walucie_obcej_bez_dekretu_nie_podaje_konta_zaliczek(spolka):
    """Niezaksięgowana zaliczka w walucie obcej: program jej nie zadekretuje (`ksiegi.zaliczka_waluta_obca_nieobslugiwana`),
    więc rozwiązanie nie podaje polecenia z `--konto-zaliczek`, tylko mówi, że zaksięgowanie jest poza programem."""
    cfg, conn = spolka.cfg, spolka.conn
    _pobierz_zaliczki(cfg)
    zal_id = _id_faktury(conn, _KSEF_ZAL)
    conn.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = ?", (zal_id,))
    conn.commit()

    problem = _problem(cfg, conn, "2026-10", "ZAL/2026/10", "zakup_niezaksiegowany")

    assert problem is not None
    assert "--konto-zaliczek" not in problem.rozwiazanie
    assert "zaliczka_waluta_obca_nieobslugiwana" in problem.rozwiazanie


def test_podsumowanie_pobrania_pokazuje_fakture_nieznanego_rodzaju():
    """Ekran i strona pokazują fakturę o nieznanym rodzaju osobno od konfliktów rejestru, z numerem KSeF i powodem."""
    opis = "1111111111-N1: KSeF podał nieznany rodzaj faktury 'Nowy'; faktura nie trafiła do bazy."
    wynik = {
        "nowe": [], "kwarantanna": [], "konflikty_rejestru": [], "skrot_niezgodny": [], "naprawione": [],
        "naprawa_bledy": [], "ostrzezenia_bezpieczenstwa": [], "zbiorcze_bledy": [], "nieznany_rodzaj": [opis],
    }

    linie = podsumuj("ksef_pull", {"wynik": wynik})

    assert "Nieznany rodzaj faktury (nie wstawiono): 1." in linie
    assert "Konflikt z rejestrem dokumentów (nie wstawiono): 0." in linie
    assert f"NIEZNANY RODZAJ {opis}" in linie


@pytest.mark.parametrize(
    "przyczyna, miesiac, kol15_korekty, kol11_korekty",
    [
        ("pozostale", "2026-12", "0.00", "1000.00"),
        ("blad_rachunkowy", "2026-10", "-1000.00", "0.00"),
    ],
)
def test_korekta_jdg_z_ksef_ksieguje_koszt_wedlug_przyczyny(cfg, przyczyna, miesiac, kol15_korekty, kol11_korekty):
    """Rodzaj `Kor` z KSeF trafia do KPiR jako korekta, bo program zna pisownię KOR. Przyczyna decyduje o miesiącu:
    `pozostale` to koszt w miesiącu otrzymania, a `blad_rachunkowy` wraca do miesiąca pierwotnego."""
    _pobierz_faktury(cfg)
    conn = _przygotuj_ksiegi(cfg)
    try:
        fv_id = _id_faktury(conn, _KSEF_FV)
        kor_id = _id_faktury(conn, _KSEF_KOR)
        assert _rodzaj(conn, kor_id) == "KOR"
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup FV"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )

        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta"), miesiac=miesiac,
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty=przyczyna,
        )

        assert _kpir(conn, wynik.wpis_id) == (Decimal(kol15_korekty), Decimal(kol11_korekty))
        assert _k_43(conn, kor_id) == Decimal("-230.00")
        assert _k_43(conn, fv_id) == Decimal("2300.00")
    finally:
        conn.close()


def test_zaliczka_i_korekta_zaliczki_jdg_ida_w_koszt_i_przychod_wedlug_miesiaca(cfg):
    """Zaliczka `Zal` z KSeF wchodzi w KPiR jak zwykły zakup w miesiącu wystawienia (2026-10): kol. 15 = 1000,00,
    K_43 = 230,00. Korekta zaliczki `KorZal` -500,00 netto z przyczyną `pozostale` wchodzi w grudzień bez innych kosztów
    tego miesiąca: kol. 15 = 0,00, nadwyżka 500,00 to kol. 11, a K_43 = -115,00."""
    _pobierz_zaliczki(cfg)
    conn = _przygotuj_ksiegi(cfg)
    try:
        zal_id = _id_faktury(conn, _KSEF_ZAL)
        kor_id = _id_faktury(conn, _KSEF_KOR_ZAL)
        assert _rodzaj(conn, zal_id) == "ZAL"
        assert _rodzaj(conn, kor_id) == "KOR_ZAL"

        wynik_zal = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, zal_id, kontekst=kontekst_testowy("zaliczka"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )
        assert _kpir(conn, wynik_zal.wpis_id) == (Decimal("1000.00"), Decimal("0"))
        assert _k_43(conn, zal_id) == Decimal("230.00")

        wynik_kor = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta zaliczki"), miesiac="2026-12",
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty="pozostale",
        )
        assert _kpir(conn, wynik_kor.wpis_id) == (Decimal("0"), Decimal("500.00"))
        assert _k_43(conn, kor_id) == Decimal("-115.00")
    finally:
        conn.close()


def test_korekta_srodka_z_ksef_zmienia_tylko_vat_w_rejestrze(cfg):
    """Środek 20 000,00 zł netto z 4 600,00 zł VAT (pełne odliczenie) z KSeF, potem korekta KOR -5 000,00 zł netto
    i -1 150,00 zł VAT z przyczyną `pozostale`. Korekta nie wchodzi do KPiR: koszt oryginału to odpisy.
    Ręcznie: 5 000 x 23 % = 1 150, więc K_40 = -5 000,00 i K_41 = -1 150,00 w rejestrze korekty."""
    xml_fv = _xml_srodka_zakupu("FV/2026/12", date(2026, 12, 10))
    xml_kor = _xml_korekty_srodka("FK/2026/12", date(2026, 12, 28))
    meta_fv = _meta_faktury(_KSEF_SRODEK, "FV/2026/12", "2026-12-10", "Vat", 20000.0, 4600.0, 24600.0)
    meta_kor = _meta_faktury(_KSEF_KOR_SRODEK, "FK/2026/12", "2026-12-28", "Kor", -5000.0, -1150.0, -6150.0)
    meta_kor["acquisitionDate"] = "2026-12-28T10:00:05+00:00"
    meta_kor["invoicingDate"] = "2026-12-28T10:00:00+00:00"
    assert sorted(_pobierz(cfg, [(meta_fv, xml_fv), (meta_kor, xml_kor)])) == sorted([_KSEF_SRODEK, _KSEF_KOR_SRODEK])
    conn = _przygotuj_ksiegi(cfg)
    try:
        fv_id = _id_faktury(conn, _KSEF_SRODEK)
        kor_id = _id_faktury(conn, _KSEF_KOR_SRODEK)
        assert _rodzaj(conn, kor_id) == "KOR"
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup środka"), miesiac="2026-12",
            kolumna_kosztu="15", odliczenie="pelne", srodek_trwaly=True,
        )

        wynik = uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta środka"), miesiac="2026-12",
            kolumna_kosztu="15", przyczyna_korekty="pozostale",
        )

        assert wynik.wpis_id is None
        assert wynik.opis_kosztu == uslugi_kpir.OPIS_KOREKTY_SRODKA_TRWALEGO
        k_40, k_41 = conn.execute(
            "SELECT k_40, k_41 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (kor_id,)
        ).fetchone()
        assert (Decimal(str(k_40)), Decimal(str(k_41))) == (Decimal("-5000.00"), Decimal("-1150.00"))
    finally:
        conn.close()


def test_korekta_z_kosztem_z_ksef_bierze_prawo_oryginalu(cfg):
    """Oryginał 10 000,00 zł netto i 2 300,00 zł VAT (invoiceType `Vat`) i korekta -1 000,00 i -230,00 (`Kor`) z KSeF.
    Oryginał z częściowym odliczeniem 0,5, korekta bez wyboru prawa, przyczyna `pozostale`, w 12.2026.
    Ręcznie: 230 x 0,5 = 115, więc K_43 korekty = -115,00 zł. Dziś K_43 = -230,00 zł, bo prawo było domyślne."""
    _pobierz_faktury(cfg)
    conn = _przygotuj_ksiegi(cfg)
    try:
        fv_id = _id_faktury(conn, _KSEF_FV)
        kor_id = _id_faktury(conn, _KSEF_KOR)
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup FV"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="czesciowe", proporcja=Decimal("0.5"),
            podstawa_czesciowego="prewspolczynnik_86_2a",
        )

        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta"), miesiac="2026-12",
            kolumna_kosztu="15", przyczyna_korekty="pozostale",
        )

        assert _k_43(conn, kor_id) == Decimal("-115.00")
    finally:
        conn.close()


def _kurs_tabeli_eur(request: httpx.Request) -> httpx.Response:
    """Atrapa tabeli NBP A: 4,3000 dla dnia roboczego przed fakturą (9.10.2026), 4,5000 dla dnia przed korektą (27.11.2026)."""
    kursy = {"2026-10-09": 4.3, "2026-11-27": 4.5}
    for dzien, kurs in kursy.items():
        if request.url.path.endswith(f"/{dzien}/"):
            return httpx.Response(
                200,
                json=[{"table": "A", "no": "000/A/NBP/2026", "effectiveDate": dzien,
                       "rates": [{"currency": "euro", "code": "EUR", "mid": kurs}]}],
            )
    return httpx.Response(404, json={"code": 404, "message": "Brak tabeli"})


def _w_euro(xml: bytes) -> bytes:
    """Ten sam FA(3) z walutą EUR na każdym `KodWaluty`; skrót nagłówka liczy się już z tego XML."""
    return re.sub(rb"<KodWaluty>[A-Z]{3}</KodWaluty>", b"<KodWaluty>EUR</KodWaluty>", xml)


def test_korekta_walutowa_z_ksef_idzie_po_kursie_oryginalu(cfg):
    """Oryginał w EUR (invoiceType `Vat`): 10 000 EUR netto i 2 300 EUR VAT z 12.10.2026, kurs 4,3000 z tabeli 9.10.2026.
    Korekta -1 000 EUR netto i -230 EUR VAT (`Kor`) z 30.11.2026, kurs 4,5000 z tabeli 27.11.2026, obie z KSeF przez pull,
    obie w 2026-10, korekta z przyczyną `blad_rachunkowy`. Ręcznie: koszt korekty = -1 000 x 4,3000 = -4 300,00 zł (kol. 15),
    K_42 = -4 300,00 zł, K_43 = -230 x 4,3000 = -989,00 zł. Przed poprawką korekta idzie po własnym kursie 4,5000:
    kol. 15 = -4 500,00 zł, K_43 = -1 035,00 zł, więc asercja na kol. 15 pada."""
    xml_fv = _w_euro(_xml_faktury_zakupu("FV/2026/10", date(2026, 10, 12)))
    xml_kor = _w_euro(_xml_korekty_zakupu("FK/2026/11", date(2026, 11, 30)))
    meta_fv = _meta_faktury(_KSEF_FV, "FV/2026/10", "2026-10-12", "Vat", 10000.0, 2300.0, 12300.0)
    meta_kor = _meta_faktury(_KSEF_KOR, "FK/2026/11", "2026-11-30", "Kor", -1000.0, -230.0, -1230.0)
    meta_kor["acquisitionDate"] = "2026-12-01T10:00:05+00:00"
    meta_kor["invoicingDate"] = "2026-12-01T10:00:00+00:00"
    for meta in (meta_fv, meta_kor):
        meta["currency"] = "EUR"
    client = _klient_faktur(
        [meta_fv, meta_kor], _HWM,
        {_KSEF_FV: (xml_fv, _skrot_naglowka(xml_fv)), _KSEF_KOR: (xml_kor, _skrot_naglowka(xml_kor))},
        [],
    )
    kursy = httpx.Client(transport=httpx.MockTransport(_kurs_tabeli_eur))
    wynik = _pull(cfg, srodowisko="test", client=client, kursy_client=kursy)
    assert sorted(wynik.nowe) == sorted([_KSEF_FV, _KSEF_KOR])

    conn = _przygotuj_ksiegi(cfg)
    try:
        fv_id = _id_faktury(conn, _KSEF_FV)
        kor_id = _id_faktury(conn, _KSEF_KOR)
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, fv_id, kontekst=kontekst_testowy("zakup FV"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne",
        )
        uslugi_kpir.zaksieguj_zakup_i_eksportuj(
            cfg, conn, kor_id, kontekst=kontekst_testowy("korekta"), miesiac="2026-10",
            kolumna_kosztu="15", odliczenie="pelne", przyczyna_korekty="blad_rachunkowy",
        )

        kol15 = conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE zrodlo_typ = 'faktura_zakupu' AND zrodlo_id = ?",
            (kor_id,),
        ).fetchone()[0]
        assert Decimal(str(kol15)) == Decimal("-4300.00")
        k_42, k_43 = conn.execute(
            "SELECT k_42, k_43 FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (kor_id,)
        ).fetchone()
        assert (Decimal(str(k_42)), Decimal(str(k_43))) == (Decimal("-4300.00"), Decimal("-989.00"))
    finally:
        conn.close()
