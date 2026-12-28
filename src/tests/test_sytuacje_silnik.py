"""Silnik sytuacji podatkowych: `uslugi.sytuacje.silnik`, wykrywacz B01 i liczenia.

Liczby policzono ręcznie, niezależnie od kodu:
- VAT 8 000 zł za 2026-10, termin 25.11.2026 (środa), dzień 23.12.2026: 28 dni po terminie.
- odsetki 8 000 × 10,50 % × 28 / 365 = 64,44 zł, do złotych 64 zł.
- odsetki z mnożnikiem 150 %: 8 000 × 10,50 % × 1,5 × 28 / 365 = 96,66 zł, do złotych 97 zł.
- razem 8 000 + 64 = 8 064 zł.

Większość testów podmienia `uslugi.zaleglosci.zaleglosci` pozycjami budowanymi w teście. Odsetki przechodzą
przez prawdziwe `_z_odsetkami`, więc liczy je ten sam kod co w programie. Test `test_prawdziwe_zaleglosci...`
idzie przez prawdziwe zaległości, z fakturą sprzedaży i bez złożonego JPK.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import BladProgramuError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import ryczalt as podatki_ryczalt
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.sytuacje import silnik, zapis
from eliczydlo.uslugi.sytuacje import wykrywacze as sy_wykrywacze
from eliczydlo.uslugi.sytuacje.stan import Stan
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

DZIS = date(2026, 12, 23)
TERMIN_VAT = date(2026, 11, 25)
KLUCZ = "JPK_V7M:2026-10"


def _cfg(tmp_path: Path, start: date = date(2026, 1, 1)) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": start},
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {"baza_danych": "dane/k.db", "eksport": "dane/eksport", "biezace": "biezace"},
        },
    )


def _baza(tmp_path: Path, nazwa: str = "sytuacje.db", *, profil: bool = True):
    polaczenie = db.polacz(tmp_path / nazwa)
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    if profil:
        oznacz_profil_vat(polaczenie)
    return polaczenie


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return _cfg(tmp_path)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = _baza(tmp_path)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def zaleglosci_podmiotu(monkeypatch: pytest.MonkeyPatch) -> dict:
    stan: dict = {"wynik": None, "wywolania": 0}

    def podmiana(cfg, conn, *, dzisiaj=None, z_kopii=False):
        stan["wywolania"] += 1
        if isinstance(stan["wynik"], Exception):
            raise stan["wynik"]
        return stan["wynik"]

    monkeypatch.setattr(uslugi_zaleglosci, "zaleglosci", podmiana)
    return stan


def _pozycja(obowiazek: str, czego_brak: str, okres: str, termin: date, brakuje: Decimal | None = None):
    return uslugi_zaleglosci.Zaleglosc(
        obowiazek=obowiazek,
        czego_brak=czego_brak,
        okres=okres,
        termin=termin,
        termin_ustawowy=termin,
        dni_po_terminie=(DZIS - termin).days,
        brakuje=brakuje,
        zdanie="",
        naprawa="",
    )


def _zaleglosci(*pozycje, nie_sprawdzono=()):
    gotowe = tuple(uslugi_zaleglosci._z_odsetkami(p, DZIS) for p in pozycje)
    return uslugi_zaleglosci.Zaleglosci(na_dzien=DZIS, pozycje=gotowe, nie_sprawdzono=tuple(nie_sprawdzono))


def _vat_8000_bez_jpk():
    return _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        _pozycja("VAT", "wpłata", "2026-10", TERMIN_VAT, Decimal("8000")),
    )


def test_vat_bez_jpk_daje_jeden_wiersz_b01_z_odsetkami_i_razem(cfg, conn, zaleglosci_podmiotu):
    """Liczby policzone ręcznie. VAT 8 000 zł, termin 25.11.2026, dzień 23.12.2026: 28 dni po terminie.
    Odsetki zwykłe: 8 000 × 10,50 % × 28 / 365 = 64,44 zł, do złotych 64 zł. Przy ujawnieniu przez urząd
    mnożnik 150 %: 8 000 × 10,50 % × 1,5 × 28 / 365 = 96,66 zł, do złotych 97 zł. Razem 8 000 + 64 = 8 064 zł."""
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
    assert wynik.wiersze[0].karta == "B01"
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"] == "8 000,00 zł"
    assert liczby["Odsetki na dziś"] == "64,00 zł"
    assert liczby["Odsetki przy ujawnieniu przez urząd"] == "97,00 zł"
    assert liczby["Razem do zapłaty"] == "8 064,00 zł"
    assert liczby["Liczba kolejnych okresów bez JPK"] == "1"


def test_bez_odpowiedzi_zadne_wyjscie_nie_jest_mozliwe_i_pytan_najwyzej_trzy(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert widok.wazna
    assert all(wyjscie.stan != "mozliwe" for wyjscie in widok.wyjscia)
    assert len(widok.pytania) == 3, "karta B01 ma więcej pytań niż limit, więc program pokazuje dokładnie trzy"


def test_zaplacony_vat_daje_zero_bez_tekstu_o_niezaplaconym_vat(cfg, conn, zaleglosci_podmiotu):
    """Zaległości nie mają pozycji VAT za 2026-10 (VAT zapłacony), więc obie kwoty to 0,00 zł i nie ma tekstu o niezapłaconym VAT."""
    zaleglosci_podmiotu["wynik"] = _zaleglosci(_pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT))

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"] == "0,00 zł"
    assert liczby["Razem do zapłaty"] == "0,00 zł"
    assert widok.najpierw == "JPK za 2026-10 nie jest złożony."
    assert "nie jest zapłacony" not in widok.najpierw
    assert "moze_zaplacic" not in [pytanie.fakt for pytanie in widok.pytania]


def test_odmowa_wyliczenia_vat_daje_kwoty_program_nie_zna_z_powodem(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT),
        nie_sprawdzono=(
            uslugi_zaleglosci.Nieustalone("2026-10", "wpłata VAT", "wpłata VAT: nie umiemy policzyć VAT."),
        ),
    )

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"].startswith("kwoty program nie zna")
    assert "nie umiemy policzyć VAT" in liczby["Zaległy VAT za okres"]
    assert liczby["Razem do zapłaty"].startswith("kwoty program nie zna")


def test_v7k_za_lipiec_bez_wplaty_daje_zero_i_tekst_bez_kwoty(cfg, conn, zaleglosci_podmiotu):
    # Lipiec to pierwszy miesiąc kwartału: VAT płaci się za kwartał dopiero w 3. miesiącu, więc brak wpłaty to zero.
    zaleglosci_podmiotu["wynik"] = _zaleglosci(_pozycja("JPK_V7K", "złożenie", "2026-07", date(2026, 8, 25)))

    widok = silnik.otworz(cfg, conn, kod="B01", klucz="JPK_V7K:2026-07", dzisiaj=DZIS)

    assert dict(widok.liczby)["Zaległy VAT za okres"] == "0,00 zł"
    assert widok.najpierw == "JPK za 2026-07 nie jest złożony."
    assert "moze_zaplacic" not in [pytanie.fakt for pytanie in widok.pytania]


def test_v7k_za_wrzesien_z_niedoplata_8000_daje_8000_z_vat_kwartalnego(cfg, conn, zaleglosci_podmiotu):
    """Kwota 8 000 zł to niedopłata VAT kwartalnego z danych wejściowych, nie wynik odsetek. Termin 26.10.2026."""
    termin = date(2026, 10, 26)
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        _pozycja("JPK_V7K", "złożenie", "2026-09", termin),
        _pozycja("VAT (kwartał)", "wpłata", "2026-09", termin, Decimal("8000")),
    )

    widok = silnik.otworz(cfg, conn, kod="B01", klucz="JPK_V7K:2026-09", dzisiaj=DZIS)

    assert dict(widok.liczby)["Zaległy VAT za okres"] == "8 000,00 zł"
    assert widok.najpierw == "JPK za 2026-09 nie jest złożony, a VAT nie jest zapłacony w całości."


def test_jdg_bez_profilu_daje_pusta_liste_i_wpis_status_vat(cfg, tmp_path, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    conn = _baza(tmp_path, "bez_profilu.db", profil=False)
    try:
        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    finally:
        conn.close()

    assert wynik.wiersze == ()
    assert ("B01", "Uzupełnij profil podatkowy, bez niego nie wiemy, które karty Cię dotyczą.") in wynik.nie_sprawdzono


def test_zmiana_statusu_vat_1_grudnia_wybiera_karte_wedlug_dnia_okresu(cfg, tmp_path, zaleglosci_podmiotu):
    conn = _baza(tmp_path, "zmiana.db", profil=False)
    try:
        oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_do=date(2026, 11, 30))
        oznacz_profil_vat(conn, status_vat="zwolniony", obowiazuje_od=date(2026, 12, 1))

        # Październik to czynny VAT: karta B01 się pokazuje.
        zaleglosci_podmiotu["wynik"] = _zaleglosci(_pozycja("JPK_V7M", "złożenie", "2026-10", TERMIN_VAT))
        assert [w.klucz for w in silnik.wykryj(cfg, conn, dzisiaj=DZIS).wiersze] == [KLUCZ]

        # Grudzień to zwolniony VAT: karta B01 (wymaga czynnego) nie wchodzi i nie ma powodu w „nie sprawdzono”.
        zaleglosci_podmiotu["wynik"] = _zaleglosci(_pozycja("JPK_V7M", "złożenie", "2026-12", date(2027, 1, 25)))
        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
        assert wynik.wiersze == ()
        assert wynik.nie_sprawdzono == ()
    finally:
        conn.close()


def test_karta_spoza_formy_daje_odmowe_z_nazwa_formy(cfg, conn, zaleglosci_podmiotu, monkeypatch):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    prawdziwa_karta = ks.karta
    wpis = replace(next(w for w in ks.indeks() if w.kod == "B01"), formy=("sp_zoo",))
    monkeypatch.setattr(ks, "indeks", lambda: (wpis,))
    monkeypatch.setattr(ks, "karta", lambda kod: replace(prawdziwa_karta(kod), formy=("sp_zoo",)))

    with pytest.raises(BladProgramuError) as blad:
        silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert blad.value.kod == "sytuacje.nie_dla_tej_firmy"
    assert str(blad.value) == "Ta karta dotyczy innych firm: spółki z ograniczoną odpowiedzialnością."


def _karta_przykrywajaca(*, wazna_do: date):
    b01 = ks.karta("B01")
    karta = replace(b01, kod="B99", tytul="Karta testowa", przykrywa=("B01",), wazna_do=wazna_do)
    wpis = ks.WpisIndeksu(
        kod="B99",
        tytul="Karta testowa",
        skrot_listy=b01.skrot_listy,
        slowa=(),
        formy=b01.formy,
        vat="kazdy",
        rodzaj="termin",
        przykrywa=("B01",),
    )
    return karta, wpis


def _podmien_karte_przykrywajaca(monkeypatch: pytest.MonkeyPatch, *, wazna_do: date) -> None:
    prawdziwa_karta = ks.karta
    prawdziwe_indeks = ks.indeks
    karta, wpis = _karta_przykrywajaca(wazna_do=wazna_do)
    monkeypatch.setattr(ks, "karta", lambda kod: karta if kod == "B99" else prawdziwa_karta(kod))
    monkeypatch.setattr(
        ks, "indeks", lambda: tuple(w for w in prawdziwe_indeks() if w.kod == "B01") + (wpis,)
    )

    def wykrywacz_b99(stan: Stan) -> tuple[sy_wykrywacze.Trafienie, ...]:
        return (
            sy_wykrywacze.Trafienie(
                karta="B99", klucz="X:2026-10", okres="2026-10", termin=TERMIN_VAT,
                kwota=Decimal("100"), pozycja_skrzynki=None,
            ),
        )

    monkeypatch.setitem(sy_wykrywacze.WYKRYWACZE, "B99", wykrywacz_b99)


def test_wazna_karta_z_przykryciem_chowa_b01_o_tym_samym_okresie(cfg, conn, zaleglosci_podmiotu, monkeypatch):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    _podmien_karte_przykrywajaca(monkeypatch, wazna_do=date(2027, 6, 30))

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.karta for w in wynik.wiersze] == ["B99"]
    assert [w.karta for w in wynik.schowane] == ["B01"]


def test_niewazna_karta_nie_chowa_b01(cfg, conn, zaleglosci_podmiotu, monkeypatch):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    _podmien_karte_przykrywajaca(monkeypatch, wazna_do=date(2026, 12, 1))

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert {w.karta for w in wynik.wiersze} == {"B01", "B99"}
    assert wynik.schowane == ()


def test_ze_skrzynki_bierze_pozycje_po_przedrostku_bez_kwoty(cfg, conn):
    pozycja = uslugi_skrzynka.PozycjaSkrzynki(
        identyfikator="zalegle:JPK_V7M:2026-10:złożenie",
        kategoria="Terminy",
        waga="Wysoki",
        tytul="Złożenie JPK",
        zdanie="JPK za październik nie jest złożony.",
        termin=TERMIN_VAT,
        termin_tekst="25.11.2026",
        zrodlo="JPK",
        cel_nawigacji="JPK",
        naprawa="jpk v7m --okres 2026-10",
    )
    skrzynka = uslugi_skrzynka.Skrzynka(okres="2026-12", rok=2026, pozycje=(pozycja,), liczniki=(), bledy_zrodel=())
    stan = Stan(cfg, conn, DZIS, skrzynka=skrzynka)

    trafienia = sy_wykrywacze.ze_skrzynki(stan, "B02", "zalegle:")

    assert len(trafienia) == 1
    assert trafienia[0].karta == "B02"
    assert trafienia[0].klucz == "zalegle:JPK_V7M:2026-10:złożenie"
    assert trafienia[0].kwota is None
    assert trafienia[0].powod_kwoty
    assert sy_wykrywacze.ze_skrzynki(stan, "B02", "inne:") == ()


def test_wyjatek_wykrywacza_idzie_do_nie_sprawdzono_i_nie_gasi_reszty(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = RuntimeError("uszkodzone dane")

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert wynik.wiersze == ()
    assert any(karta == "B01" and "uszkodzone dane" in powod for karta, powod in wynik.nie_sprawdzono)


def test_odczyt_nie_zapisuje_i_kod_stanu_zgadza_sie_z_kod_planu(cfg, conn, zaleglosci_podmiotu):
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()
    przed = conn.total_changes

    silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert conn.total_changes == przed
    assert plan_zmiany.kod_planu(json.loads(widok.stan_kodu)) == widok.kod_stanu


@pytest.mark.parametrize("liczba_okresow", [1, 10])
def test_wykryj_czyta_zaleglosci_raz_i_liczy_okresy_bez_jpk(cfg, tmp_path, zaleglosci_podmiotu, liczba_okresow):
    # Okresy od stycznia 2026 do października: każdy bez złożenia JPK_V7M, a każdy termin minął przed dniem 23.12.2026.
    okresy = [f"2026-{miesiac:02d}" for miesiac in range(1, liczba_okresow + 1)]
    zaleglosci_podmiotu["wynik"] = _zaleglosci(
        *[_pozycja("JPK_V7M", "złożenie", okres, date(2026, int(okres[5:]) + 1, 25)) for okres in okresy]
    )
    conn = _baza(tmp_path, f"okresy-{liczba_okresow}.db")
    try:
        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
        najstarszy = okresy[0]
        widok = silnik.otworz(cfg, conn, kod="B01", klucz=f"JPK_V7M:{najstarszy}", dzisiaj=DZIS)
    finally:
        conn.close()

    assert zaleglosci_podmiotu["wywolania"] == 2
    assert len(wynik.wiersze) == 1
    assert len(wynik.wiersze[0].inne) == liczba_okresow - 1
    assert dict(widok.liczby)["Liczba kolejnych okresów bez JPK"] == str(liczba_okresow)


def test_brak_stawki_odsetek_daje_kwoty_nie_zna_i_karta_zostaje_do_wazna_do(cfg, conn, zaleglosci_podmiotu, monkeypatch):
    """VAT 8 000 zł z terminem 25.11.2026 (dane wejściowe). Brak stawki odsetek to „kwoty program nie zna” z powodem,
    a kwota VAT i termin zostają. Po dniu ważności karty tekst „Termin” to ten sam termin 25.11.2026."""
    prawdziwe = rejestr_regul.obowiazujaca

    def bez_stawki(klucz, na_dzien):
        if klucz == rejestr_regul.ODSETKI_ZA_ZWLOKE_STAWKA:
            raise PodatkiError("Brak stawki odsetek za zwłokę na ten dzień.", kod="rejestr.brak_stawki")
        return prawdziwe(klucz, na_dzien)

    monkeypatch.setattr(rejestr_regul, "obowiazujaca", bez_stawki)
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    liczby = dict(widok.liczby)
    assert widok.wazna
    assert liczby["Odsetki na dziś"].startswith("kwoty program nie zna")
    assert "Brak stawki" in liczby["Odsetki na dziś"]
    assert liczby["Zaległy VAT za okres"] == "8 000,00 zł"

    po_waznosci = ks.karta("B01").wazna_do + timedelta(days=1)
    nieaktualna = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=po_waznosci)
    widok_tekst = repr(nieaktualna)
    assert not nieaktualna.wazna
    assert nieaktualna.wyjscia == ()
    assert "Termin: 25.11.2026." == nieaktualna.do_kiedy
    assert "Ta karta jest nieaktualna od" in nieaktualna.komunikat
    assert "czynny żal" not in widok_tekst
    assert "zapłać" not in widok_tekst


def test_prawdziwe_zaleglosci_bez_podmiany_daja_b01_z_kwotami_i_znikaja_po_zlozeniu(tmp_path):
    # Bez podmiany pozycji: faktura sprzedaży za październik z VAT 8 000 zł, bez złożonego JPK_V7M i bez wpłaty.
    cfg = _cfg(tmp_path, start=date(2026, 10, 1))
    conn = _baza(tmp_path, "prawdziwe.db")
    try:
        zapisz_nadwyzke_otwarcia(conn, "2026-10", Decimal("0"))
        faktura = _dodaj_fakture_sprzedazy(
            conn, numer="FV/2026/1", data="2026-10-12", pozycje=(("23", "34782.61", "8000.00"),)
        )
        rv.zasilanie_sprzedaz(conn, faktura)

        pozycje = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS).pozycje
        (vat,) = [p for p in pozycje if p.obowiazek == "VAT" and p.czego_brak == "wpłata" and p.okres == "2026-10"]
        assert vat.brakuje == Decimal("8000")

        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
        assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
        liczby = dict(silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS).liczby)
        assert liczby["Odsetki na dziś"] == "64,00 zł"
        assert liczby["Razem do zapłaty"] == "8 064,00 zł"

        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
            "VALUES ('inny', 'JPK_V7M', '2026-10', '2026-11-20T09:00:00', 'przyjete', 'recznie')"
        )
        conn.commit()
        assert silnik.wykryj(cfg, conn, dzisiaj=DZIS).wiersze == ()
    finally:
        conn.close()


def test_karta_z_tabela_porownania_form_zmienia_wiersze_i_zostawia_pytanie_z_odpowiedzia(
    cfg, conn, zaleglosci_podmiotu, monkeypatch
):
    """Sztuczna karta B01 z liczeniem `porownanie_form` i pytaniem o przychód, składki społeczne 0, ryczałt 12 %,
    składka ryczałtu 1 000 zł miesięcznie.

    Przychód 200 000, koszty 40 000: na rękę ryczałt 124 720, liniowy 123 250, skala 122 000 (rachunek w
    `test_podatki_skutek_kwoty`). Przychód 150 000, koszty 40 000, dochód 110 000:
    skala PIT 110 000 · 0,12 − 3 600 = 9 600, składka 9 900, razem 19 500, na rękę 150 000 − 40 000 − 19 500 = 90 500;
    liniowy składka 4,9 % = 5 390, podstawa 110 000 − 5 390 = 104 610, PIT 19 % = 19 876, razem 25 266,
    na rękę 150 000 − 40 000 − 25 266 = 84 734; ryczałt składka 12 000, podstawa 150 000 − 6 000 = 144 000,
    podatek 17 280, razem 29 280, na rękę 150 000 − 40 000 − 29 280 = 80 720."""
    karta = replace(
        ks.karta("B01"),
        liczenia=(
            ks.Liczenie(
                nazwa="tabela",
                etykieta="Porównanie form",
                rodzaj="porownanie_form",
                parametry=(
                    ("przychod_z", "przychod"),
                    ("koszty_z", "koszty"),
                    ("spoleczne_z", "spoleczne"),
                    ("fundusz_pracy_z", "fundusz"),
                    ("stawka", "0.12"),
                ),
                wzor="",
                dane="",
            ),
        ),
        pytania=tuple(
            ks.Pytanie(fakt=fakt, tresc=tresc, typ="kwota", odpowiedzi=(), po_co="test")
            for fakt, tresc in (
                ("przychod", "Ile wyniósł przychód w roku?"),
                ("koszty", "Ile wyniosły koszty w roku?"),
                ("spoleczne", "Ile wyniosły składki społeczne w roku?"),
                ("fundusz", "Ile wyniosły składki na Fundusz Pracy w roku? Wpisz 0, jeśli ich nie płacisz."),
            )
        ),
    )
    monkeypatch.setattr(ks, "karta", lambda kod: karta if kod == "B01" else ks.karta(kod))
    monkeypatch.setattr(podatki_ryczalt, "skladka_zdrowotna_ryczalt_miesieczna", lambda rok, przychody: Decimal("1000"))
    zaleglosci_podmiotu["wynik"] = _vat_8000_bez_jpk()

    def odpowiedz_tabeli(przychod: str) -> None:
        """Odpowiedzi człowieka idą tą samą drogą co w oknie: `zapis.odpowiedz`, a nie parametr `otworz`."""
        for fakt, wartosc in (("przychod", przychod), ("koszty", "40000"), ("spoleczne", "0"), ("fundusz", "0")):
            zapis.odpowiedz(
                cfg, conn, kontekst=kontekst_testowy("sytuacje: tabela"), karta="B01", klucz=KLUCZ,
                fakt=fakt, wartosc=wartosc, dzisiaj=DZIS,
            )

    odpowiedz_tabeli("200000")
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    assert [w.nazwa for w in widok.tabela] == ["Ryczałt", "Podatek liniowy", "Skala podatkowa"]
    assert [w.na_reke for w in widok.tabela] == ["124720,00 zł", "123250,00 zł", "122000,00 zł"]
    assert "Nie obejmuje spółki z o.o." in widok.zalozenia_tabeli
    # Zapisane wartości kwot idą w postaci `formatuj_kwote`, czyli z groszami.
    assert [(p.fakt, odp) for p, odp in widok.pytania_tabeli] == [
        ("przychod", "200000,00"), ("koszty", "40000,00"), ("spoleczne", "0,00"), ("fundusz", "0,00"),
    ]
    assert "przychod" not in [p.fakt for p in widok.do_policzenia]
    # Udana tabela nie trafia do Liczb: tam zostają tylko kwoty i odmowy z powodem.
    assert widok.liczby == ()
    with monkeypatch.context() as kontekst:
        kontekst.setattr(silnik, "MAKS_WIERSZY_TABELI", 2)
        ograniczony = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    assert [w.nazwa for w in ograniczony.tabela] == ["Ryczałt", "Podatek liniowy"]

    odpowiedz_tabeli("150000")
    zmieniony = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    assert [w.na_reke for w in zmieniony.tabela] == ["90500,00 zł", "84734,00 zł", "80720,00 zł"]
    assert [(p.fakt, odp) for p, odp in zmieniony.pytania_tabeli] == [
        ("przychod", "150000,00"), ("koszty", "40000,00"), ("spoleczne", "0,00"), ("fundusz", "0,00"),
    ]
    assert zmieniony.stan_kodu != widok.stan_kodu
