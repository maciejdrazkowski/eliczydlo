"""Testy funkcji `uslugi.podatki` dla ekranów Składka zdrowotna i ZUS
oraz Płatności: `dane_skladki_zdrowotnej`,
`zrodla_reguly`, `zapisz_wydruk_skladki`, `dane_platnosci`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import rejestr_regul, skladka_roczna, stawki, wplaty
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy


def _cfg(
    tmp_path,
    *,
    kod_urzedu: str | None = None,
    data_zakonczenia: date | None = None,
    data_rozpoczecia: date = date(2026, 7, 14),
) -> Konfiguracja:
    jpk: dict[str, str] = {}
    if kod_urzedu is not None:
        jpk["kod_urzedu_skarbowego"] = kod_urzedu
    dzialalnosc: dict[str, date] = {"data_rozpoczecia": data_rozpoczecia}
    if data_zakonczenia is not None:
        dzialalnosc["data_zakonczenia"] = data_zakonczenia
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": jpk,
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


# --- dane_skladki_zdrowotnej ---


def test_dane_skladki_zdrowotnej_skladka_do_zaplaty_zgadza_sie_z_dane_zaliczki(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane_zalicz = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")
    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    assert dane.miesiac == "2026-08"
    assert dane.skladka_do_zaplaty == f"{dane_zalicz.wynik.skladka_zdrowotna:.2f}".replace(
        ".", ","
    ) + " zł"
    # Pierwszy miesiąc działalności bez żadnego dochodu -> minimum roku
    # składkowego 2026/2027 (rejestr_regul: 432,54 zł).
    assert dane.skladka_do_zaplaty == "432,54 zł"


def test_dane_skladki_zdrowotnej_status_nieoplacone_bez_wplaty(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    assert dane.status_platnosci == "Nieopłacone"


def test_dane_skladki_zdrowotnej_status_oplacone_po_pelnej_wplacie(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    assert dane.status_platnosci == "Opłacone"


def test_dane_skladki_zdrowotnej_termin_platnosci_20_wrzesnia_przesuniety(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    oczekiwany = terminarz_model.przesun_na_dzien_roboczy(date(2026, 9, 20))
    assert dane.termin_platnosci == oczekiwany.isoformat()
    assert dane.dra_termin_zlozenia == oczekiwany.isoformat()
    assert dane.dra_okres == "2026-08"


def test_dane_skladki_zdrowotnej_wyliczenie_ma_szesc_rubryk_trzy_ze_zrodlem(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    assert len(dane.wyliczenie) == 6
    ze_zrodlem = [r for r in dane.wyliczenie if r.zrodlo]
    bez_zrodla = [r for r in dane.wyliczenie if not r.zrodlo]
    assert len(ze_zrodlem) == 3
    assert len(bez_zrodla) == 3


def test_dane_skladki_zdrowotnej_stopa_karty_i_tabeli_spojne_dla_skali(tmp_path, conn):
    """: przed tym zadaniem karta „Stopa składki” i kolumna „Stopa” w
    tabeli miesiąc po miesiącu czytały stawkę NIEZALEŻNIE od profilu —
    zawsze 4,9% (liniowiec), nawet gdy profil wskazywał skalę, a kwota
    „Składka należna”/„do zapłaty” (przez `dane_zaliczki` ->
    `wylicz_narastajaco`, już naprawione w) faktycznie liczyła 9%.
    Karta pokazywałaby błędną etykietę nad poprawną liczbą."""
    cfg = _cfg(tmp_path)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-07",
        data_zdarzenia=date(2026, 7, 15),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("40000"),
        nip_pracodawcow=[],
    )
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    karta_stopa = next(r for r in dane.wyliczenie if r.etykieta == "Stopa składki")
    wiersz_sierpien = next(w for w in dane.miesiace if w.miesiac == "2026-08")

    # 9%, nie 4,9% — i karta zgadza się z wierszem tabeli dla TEGO SAMEGO
    # miesiąca, bo obie czytają teraz to samo źródło.
    assert karta_stopa.wartosc == "9,00%"
    assert wiersz_sierpien.stopa == "9,00%"
    assert karta_stopa.zrodlo  # link „Pokaż źródła” dalej dostępny (nie fałszywie pusty)

    # Kwota faktycznie policzona 9% z podstawy 40 000 zł — nie 4,9%
    # (1960,00 zł), co karta pokazywałaby przed mimo etykiety „9,00%”
    # w tabeli, gdyby ktoś naprawił tylko jedno z dwóch miejsc.
    assert dane.skladka_do_zaplaty == "3600,00 zł"
    assert wiersz_sierpien.skladka_nalezna == "3600,00 zł"


def test_dane_skladki_zdrowotnej_miesiace_maleja_i_koncza_sie_na_docelowym(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    # Działalność od 2026-07-14 -> pierwszy miesiąc podlegania to 2026-07;
    # do sierpnia włącznie to dokładnie dwa wiersze, malejąco.
    assert [w.miesiac for w in dane.miesiace] == ["2026-08", "2026-07"]


def test_dane_skladki_zdrowotnej_wplaty_filtrowane_do_rodzaju_skladka(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("100.00"),
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    assert len(dane.wplaty) == 1
    assert dane.wplaty[0].kwota == "432,54 zł"


def test_dane_skladki_zdrowotnej_okres_przed_dzialalnoscia_odmawia(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    with pytest.raises(KonfiguracjaError, match="2026-01"):
        uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-01")


def test_dane_skladki_zdrowotnej_kafel_odejmuje_wplacone_za_miesiac(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    naleznosc = _naleznosc_w_tabeli(cfg, conn, "2026-08")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("200.00"),
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    # Kafel i wiersz tabeli za ten miesiąc mają pokazywać to samo: należna minus wpłacona.
    wiersz = next(w for w in dane.miesiace if w.miesiac == "2026-08")
    assert dane.skladka_do_zaplaty_dec == naleznosc - Decimal("200.00")
    assert dane.skladka_do_zaplaty_dec == wiersz.do_zaplaty_dec
    assert dane.skladka_do_zaplaty == formatuj_kwote(naleznosc - Decimal("200.00")) + " zł"


def test_dane_skladki_zdrowotnej_kafel_nie_schodzi_ponizej_zera(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    naleznosc = _naleznosc_w_tabeli(cfg, conn, "2026-08")
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=naleznosc + Decimal("50.00"),
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    assert dane.skladka_do_zaplaty_dec == Decimal("0")
    assert dane.skladka_do_zaplaty == "0,00 zł"


def test_dane_skladki_zdrowotnej_odmowa_za_przyszly_miesiac_nie_blokuje_karty(tmp_path, conn, monkeypatch):
    """Brak tytułu za wrzesień (jeszcze nie wpisany) nie odbiera karty za sierpień: karta liczy tylko do
    swojego miesiąca. Przed poprawką cały rok składkowy był liczony i odmowa wracała jako wyjątek."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    oryginalna = deklaracja.skladka_za_miesiac_wg_profilu

    def odmowa_od_wrzesnia(conn_, miesiac, **kwargs):
        if miesiac > "2026-08":
            raise PodatkiError("Brak tytułu za przyszły miesiąc.", kod="test.brak_tytulu")
        return oryginalna(conn_, miesiac, **kwargs)

    monkeypatch.setattr(deklaracja, "skladka_za_miesiac_wg_profilu", odmowa_od_wrzesnia)

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08")

    # Od rozpoczęcia działalności (lipiec 2026) do sierpnia włącznie, malejąco.
    assert [w.miesiac for w in dane.miesiace] == ["2026-08", "2026-07"]


def _naleznosc_w_tabeli(cfg, conn, miesiac: str) -> Decimal:
    """Składka należna za `miesiac` z tabeli miesiąc po miesiącu (osobna ścieżka od kafla)."""
    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, miesiac)
    return next(w for w in dane.miesiace if w.miesiac == miesiac).skladka_nalezna_dec


def test_dane_skladki_i_zaliczki_po_zakonczeniu_odmawiaja_zamiast_keyerror(tmp_path, conn):
    # Działalność kończy się 30.09.2026: listopad nie ma składki ani zaliczki. Wcześniej składka
    # kończyła się KeyError (500 strony), a zaliczka liczyła miesiąc bez tytułu.
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_zakonczenia=date(2026, 9, 30))

    with pytest.raises(PodatkiError) as skladka:
        uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-11")
    assert skladka.value.kod == "podatki.okres_po_zakonczeniu"
    with pytest.raises(PodatkiError) as zaliczka:
        uslugi_podatki.dane_zaliczki(cfg, conn, "2026-11")
    assert zaliczka.value.kod == "podatki.okres_po_zakonczeniu"


def test_dane_skladki_zdrowotnej_miesiac_zakonczenia_jeszcze_zostaje(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path, data_zakonczenia=date(2026, 9, 30))

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-09")

    assert dane.miesiac == "2026-09"
    assert "2026-10" not in [w.miesiac for w in dane.miesiace]


def test_tytul_kwartalnej_zaliczki_za_miesiac_startu_w_miesiacu_kwartalnym(tmp_path, conn):
    # Działalność rusza 14.09.2026 z zaliczkami kwartalnymi. Wrzesień kończy kwartał, więc tytuł to okres
    # kwartału (26K03), a nie miesięczny (26M09). Sposób rozstrzyga dzień startu, nie 1.09, który jest przed startem.
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2026, 9, 14))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 9, 14),
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=False,
    )

    tytul = uslugi_podatki.tytul_zaliczki_pit(cfg, conn, "2026-09", "1122003017")

    assert "26K03" in tytul
    assert "26M09" not in tytul


def test_ewidencja_oznacza_zaliczke_za_miesiac_startu_na_ryczalcie(tmp_path, conn):
    # Ryczałt od 14.07.2026, zaliczka PIT wpisana za lipiec. Lipiec startu bierze formę z dnia 14.07,
    # więc zaliczka da się przeklasyfikować na ryczałtową. Bez tego predykat czytał 1.07, przed startem.
    cfg = _cfg(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        forma_opodatkowania="ryczalt",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 8, 20), okres="2026-07", kwota=Decimal("100.00")
    )

    (wiersz,) = uslugi_podatki.dane_ewidencji_wplat(cfg, conn, 2026).pozycje

    assert wiersz.przeklasyfikowalna is True


def test_dane_skladki_zdrowotnej_brak_stawek_rzuca_blad_czytelny(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    with pytest.raises(PodatkiError, match="2028"):
        uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2028-01")


# --- zrodla_reguly ---


def test_zrodla_reguly_zwraca_regule_obowiazujaca_na_dzien(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    wynik = uslugi_podatki.zrodla_reguly(
        cfg, conn, rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2026, 8, 1)
    )

    assert len(wynik) == 1
    assert wynik[0].wartosc == Decimal("432.54")
    assert wynik[0] == rejestr_regul.obowiazujaca(
        rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2026, 8, 1)
    )


def test_zrodla_reguly_brak_reguly_na_dzien_rzuca_wyjatek(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    with pytest.raises(PodatkiError):
        uslugi_podatki.zrodla_reguly(
            cfg, conn, rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM, date(2028, 2, 1)
        )


# --- zapisz_wydruk_skladki ---


def test_zapisz_wydruk_skladki_zapisuje_plik_z_tabela_miesieczna(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    sciezka = uslugi_podatki.zapisz_wydruk_skladki(
        cfg, conn, rok_skladkowy=2026, dzis=date(2026, 8, 20)
    )

    assert sciezka.exists()
    assert sciezka.name == "2026-skladka-zdrowotna-podglad.md"
    tresc = sciezka.read_text(encoding="utf-8")
    assert "Składki miesięczne roku składkowego" in tresc
    assert "2026-07" in tresc
    # To NIE jest pełne rozliczenie roczne (dopłata/nadpłata); podgląd
    # składki go nie pokazuje.
    assert "NADPŁATA" not in tresc.upper() or "Rozstrzygnięcie" not in tresc


def test_zapisz_wydruk_skladki_bez_miesiecy_odmawia(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    # Rok składkowy 2024/2025 kończy się 31.01.2025 — cały przed
    # rozpoczęciem działalności (2026-07-14) -> nie ma czego wydrukować.
    with pytest.raises(PodatkiError):
        uslugi_podatki.zapisz_wydruk_skladki(cfg, conn, rok_skladkowy=2024, dzis=date(2026, 8, 20))


# --- dane_platnosci ---


def test_dane_platnosci_trzy_zobowiazania_w_kolejnosci_pit_skladka_vat(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    assert [z.nazwa for z in dane.zobowiazania] == ["PIT-36L", "Składka zdrowotna", "VAT"]
    # Profil liniowy: zaliczka idzie symbolem PPL (art. 44 ustawy o PIT), nie PIT-36L (zeznanie roczne).
    assert dane.zobowiazania[0].symbol_formularza == "PPL"
    assert dane.liczba_uzgodnionych_w_banku == "brak wpłat za okres"


def test_dane_platnosci_profil_skala_nazywa_zaliczke_pit_formularzem_skali(tmp_path, conn):
    """Profil skali od 1 stycznia: wiersz zaliczki niesie zeznanie skali PIT-36 i symbol zaliczki PIT, nie
    PIT-36L z liniowego wzoru. Symbol decyduje, na jakie zobowiązanie trafi przelew (mikrorachunek)."""
    cfg = _cfg(tmp_path)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    pit = dane.zobowiazania[0]
    assert pit.nazwa == "PIT-36"
    assert pit.symbol_formularza == "PIT"


def test_dane_platnosci_vat_zero_pokazuje_nie_dotyczy(tmp_path, conn):
    cfg = _cfg(tmp_path)
    # Podatnik czynny, metoda MIESIĘCZNA: bez profilu `dane_platnosci`
    # odmawia (tri-stan `jpk_kwartalny`), a ten test mierzy kalendarz
    # kwoty zerowej, nie brak kartoteki.
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    # Firma działa od 14.07.2026, więc lipiec nie był cały przed startem: nadwyżkę za sierpień wpisuje człowiek (zero).
    # Zapis nadwyżki to operacja na podmiocie, więc baza testowa musi mieć zapisanego właściciela.
    oznacz_podmiot(conn)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy())
    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    vat = dane.zobowiazania[2]
    assert vat.kwota == "0,00 zł"
    assert vat.termin_platnosci == "Nie dotyczy"
    assert vat.status == "Nie dotyczy"


def _przychod_sierpnia(conn) -> None:
    """40 000 zł przychodu w sierpniu bez kosztów. Profil liniowy i brak zapłaconej składki zdrowotnej, więc
    zaliczka PIT za sierpień to 19% × 40 000 = 7 600,00 zł. Składka zdrowotna za sierpień idzie od dochodu lipca
    (zero), czyli minimum 432,54 zł. Razem 8 032,54 zł; VAT nie dotyczy niezarejestrowanego."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Kontrahent Testowy",
        opis="Usługa",
        kwota_netto=Decimal("40000"),
        nip_pracodawcow=[],
    )


def test_dane_platnosci_do_zaplaty_razem_sumuje_pit_i_skladke(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _przychod_sierpnia(conn)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    assert [z.do_zaplaty for z in dane.zobowiazania] == ["7600,00 zł", "432,54 zł", "0,00 zł"]
    assert dane.do_zaplaty_razem == "8032,54 zł"


def test_dane_platnosci_po_terminie_zero_przed_terminem(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    assert dane.po_terminie_razem == "0,00 zł"


def test_dane_platnosci_po_terminie_dodatnie_po_terminie(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    _przychod_sierpnia(conn)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 12, 1))

    assert dane.po_terminie_razem == "8032,54 zł"
    assert dane.do_zaplaty_razem == "8032,54 zł"


def test_dane_platnosci_odbiorca_z_profilu_bez_kodu_w_configu(tmp_path, conn):
    """Odbiorca urzędu bierze kod z profilu. Brak kodu w `config.toml` nie
    zmienia wyniku, bo profil go zawiera."""
    oznacz_profil_vat(conn)
    cfg = _cfg(tmp_path)  # bez [jpk] kod_urzedu_skarbowego

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    pit = dane.zobowiazania[0]
    vat = dane.zobowiazania[2]
    skladka = dane.zobowiazania[1]
    assert pit.odbiorca == "Urząd Skarbowy Testowy, ul. Testowa 1, 00-001 Warszawa"
    assert vat.odbiorca == "Urząd Skarbowy Testowy, ul. Testowa 1, 00-001 Warszawa"
    assert skladka.odbiorca == "Zakład Ubezpieczeń Społecznych"


def test_dane_platnosci_bez_profilu_odmawia(tmp_path, conn):
    """Bez profilu nie ma kwoty PIT ani odbiorcy. `dane_platnosci` odmawia
    wyjątkiem `podatki.brak_profilu`, a kod z `config.toml` tego nie zmienia."""
    cfg = _cfg(tmp_path, kod_urzedu="1435")

    with pytest.raises(PodatkiError, match="Żaden profil podatkowy"):
        uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))


def test_dane_platnosci_odbiorca_z_profilu_niesie_nazwe_i_adres(tmp_path, conn):
    """, poziom 1 precedencji: gdy profil istnieje dla okresu, odbiorca
    niesie PEŁNE dane wpisane ręcznie przez właściciela (nazwa + adres),
    nie tylko nazwę z wykazu kodowego — i wygrywa nad kodem z
    `config.toml`, nawet gdy ten też jest ustawiony."""
    cfg = _cfg(tmp_path, kod_urzedu="0202")
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Pierwszy Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Jagiellońska 15, 03-719 Warszawa",
    )

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    assert dane.zobowiazania[0].odbiorca == (
        "Pierwszy Urząd Skarbowy Warszawa-Śródmieście, "
        "ul. Jagiellońska 15, 03-719 Warszawa"
    )


def test_dane_platnosci_brak_stawek_pokazuje_myslnik_nie_zero(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2028-01", dzisiaj=date(2028, 1, 25))

    pit = dane.zobowiazania[0]
    skladka = dane.zobowiazania[1]
    assert pit.kwota == "—"
    assert pit.status == "—"
    assert skladka.kwota == "—"
    assert skladka.status == "—"


def test_dane_platnosci_okres_przed_dzialalnoscia_odmawia(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    with pytest.raises(KonfiguracjaError):
        uslugi_podatki.dane_platnosci(cfg, conn, "2026-01", dzisiaj=date(2026, 1, 25))


def test_dane_platnosci_po_zakonczeniu_pit_i_skladka_nie_dotycza_a_vat_liczy_sie(tmp_path, conn):
    """Działalność kończy się 31.07.2026. Faktura wystawiona 05.08.2026 za usługę z lipca niesie VAT
    (VAT rodzi się przy wystawieniu), więc za sierpień jest 230,00 zł (1 000,00 netto × 23 %, ręcznie).
    PIT i składka za sierpień nie mają wyliczenia: pozycje z kwotą 0,00 zł i statusem „Nie dotyczy”, a suma
    „Do zapłaty razem” to sam VAT. Wcześniej odmowa `dane_zaliczki` zrywała cały ekran."""
    oznacz_podmiot(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1), data_zakonczenia=date(2026, 7, 31))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2020, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy())

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    pit, skladka, vat = dane.zobowiazania
    assert (pit.kwota, pit.status) == ("0,00 zł", "Nie dotyczy")
    assert pit.instrukcja_rachunku.startswith("Nie dotyczy")
    assert (skladka.kwota, skladka.status) == ("0,00 zł", "Nie dotyczy")
    assert vat.kwota == "230,00 zł"
    assert dane.do_zaplaty_razem == "230,00 zł"


def test_dane_platnosci_wplata_vat_widoczna_i_zmniejsza_do_zaplaty(tmp_path, conn):
    """: `wplacono_vat` był zaszytym `Decimal("0")` z komentarzem
    twierdzącym, że `wplata.rodzaj` dopuszcza tylko dwie wartości i że
    `zapisz_wplate` odmówi rodzaju 'vat' — oba twierdzenia fałszywe od
    migracji 0029 (`rodzaj IN (..., 'vat')`), co dowodzi
    `test_uslugi_podatki_zapisz_wplate_vat.py`. Skutek zaszytego zera:
    zarejestrowana wpłata VAT była niewidoczna na ekranie Płatności —
    `wplacono` zostawał zerem, status "Nieopłacone", a cała kwota VAT
    wchodziła do `do_zaplaty_razem` mimo faktycznej zapłaty."""
    cfg = _cfg(tmp_path)
    oznacz_podmiot(conn)
    # Podatnik czynny, metoda MIESIĘCZNA (tri-stan `jpk_kwartalny` — bez
    # profilu `dane_platnosci` odmawia, a ten test mierzy widoczność
    # zarejestrowanej wpłaty VAT).
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)
    # Lipiec nie był cały przed startem (14.07.2026), więc nadwyżkę za sierpień wpisuje człowiek (zero).
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy())

    dane_przed = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))
    assert dane_przed.liczba_uzgodnionych_w_banku == "brak wpłat za okres"
    vat_przed = dane_przed.zobowiazania[2]
    assert vat_przed.kwota == "230,00 zł"
    assert vat_przed.wplacono == "0,00 zł"
    assert vat_przed.status == "Nieopłacone"

    uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        rodzaj=wplaty.RODZAJ_VAT,
        data_tekst="2026-09-25",
        okres="2026-08",
        kwota_tekst="230",
        uwagi="",
    )

    dane_po = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))
    # Wpłata wpisana bez wyciągu: jest jedna wpłata za okres, żaden przelew z banku jeszcze jej nie uzgodnił.
    assert dane_po.liczba_uzgodnionych_w_banku == "0 z 1"
    vat_po = dane_po.zobowiazania[2]
    assert vat_po.wplacono == "230,00 zł"
    assert vat_po.status == "Opłacone"

    do_zaplaty_przed = Decimal(dane_przed.do_zaplaty_razem.replace(" zł", "").replace(",", "."))
    do_zaplaty_po = Decimal(dane_po.do_zaplaty_razem.replace(" zł", "").replace(",", "."))
    assert do_zaplaty_przed - do_zaplaty_po == Decimal("230.00")


def test_firma_od_lat_bez_deklaracji_i_wpisu_ma_pit_i_skladke_a_vat_bez_kwoty_z_powodem(tmp_path, conn):
    """Jednoosobowa firma działa od 1.01.2020, profil czynny, metoda miesięczna. Za sierpień 2026 program nie ma
    deklaracji za lipiec i nikt nie wpisał nadwyżki, więc P_39 jest nieznane: PIT i składka mają kwoty z `dane_zaliczki`,
    a VAT nie ma kwoty i niesie powód z komendą `jpk nadwyzka-otwarcia`. Sprzedaż sierpnia 1000,00 zł netto z VAT
    230,00 zł. Po wpisie zero VAT to P_51 = 230,00 − 0 = 230,00 zł (ręcznie)."""
    oznacz_podmiot(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2020, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    pit, skladka, vat = dane.zobowiazania
    wynik = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08").wynik
    assert pit.kwota == formatuj_kwote(wynik.zaliczka_biezaca) + " zł"
    assert skladka.kwota == formatuj_kwote(wynik.skladka_zdrowotna) + " zł"
    assert vat.kwota_dec is None
    assert vat.kwota == "—"
    assert "jpk nadwyzka-otwarcia --okres 2026-08" in vat.instrukcja_rachunku

    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy())

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))
    assert dane.zobowiazania[2].kwota == "230,00 zł"


def test_suma_platnosci_z_nieznanym_vat_jest_niepelna_a_nie_zerem(tmp_path, conn):
    """Ta sama firma co wyżej: VAT za sierpień 2026 bez P_39, PIT i składka mają kwoty. Suma „Do zapłaty razem”
    i „Po terminie” nie może wyglądać na pełną (ani na zero): ma być „—” z nazwą nieznanej kwoty, a liczby
    `None`. Po wpisie P_39 = 0 VAT wynosi 230,00 zł (P_51 z faktury 1000,00 + 230,00), suma wraca do liczby."""
    oznacz_podmiot(conn)
    cfg = _cfg(tmp_path, data_rozpoczecia=date(2020, 1, 1))
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2020, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer="FV/2026/1", data="2026-08-05", pozycje=(("23", "1000.00", "230.00"),)
    )
    rv.zasilanie_sprzedaz(conn, faktura_id)

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))

    assert dane.zobowiazania[2].kwota_dec is None
    assert dane.zobowiazania[0].kwota_dec is not None
    assert dane.do_zaplaty_razem == "— (suma niepełna, nieznana kwota: VAT)"
    assert dane.po_terminie_razem == "— (suma niepełna, nieznana kwota: VAT)"
    assert dane.do_zaplaty_razem_dec is None
    assert dane.po_terminie_razem_dec is None

    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, "2026-08", "0", kontekst=kontekst_testowy())

    dane = uslugi_podatki.dane_platnosci(cfg, conn, "2026-08", dzisiaj=date(2026, 8, 25))
    pit, skladka, vat = dane.zobowiazania
    assert vat.kwota_dec == Decimal("230.00")
    assert dane.do_zaplaty_razem_dec == pit.do_zaplaty_dec + skladka.do_zaplaty_dec + vat.do_zaplaty_dec


def test_status_z_flaga_dopisuje_dni_po_terminie_tylko_gdy_termin_minal(tmp_path, conn):
    """Napis „po terminie od N dni” składa usługa (okno i strona go tylko
    pokazują). Termin 2026-08 to 2026-09-21 (20.09 to niedziela); termin
    płatny DZIŚ nie jest zaległy."""
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)

    w_dniu_terminu = uslugi_podatki.dane_skladki_zdrowotnej(
        cfg, conn, "2026-08", dzisiaj=date(2026, 9, 21)
    )
    po_terminie = uslugi_podatki.dane_skladki_zdrowotnej(
        cfg, conn, "2026-08", dzisiaj=date(2026, 10, 1)
    )

    assert w_dniu_terminu.status_z_flaga == "Nieopłacone"
    assert po_terminie.status_z_flaga == "Nieopłacone — po terminie od 10 dni"
    # Status bez flagi zostaje czystym stanem płatności.
    assert po_terminie.status_platnosci == "Nieopłacone"
    wiersz = next(m for m in po_terminie.miesiace if m.miesiac == "2026-08")
    assert wiersz.status_z_flaga == "Nieopłacone — po terminie od 10 dni"


def test_status_z_flaga_oplacona_skladka_nie_jest_po_terminie(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    cfg = _cfg(tmp_path)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 9, 15),
        okres="2026-08",
        kwota=Decimal("432.54"),
    )

    dane = uslugi_podatki.dane_skladki_zdrowotnej(cfg, conn, "2026-08", dzisiaj=date(2026, 10, 1))

    assert dane.status_z_flaga == "Opłacone"
