"""Testy `uslugi.podatki` — kryterium:
"Zaliczka policzona i pokazana w oknie zgadza się co do grosza
z wynikiem tego samego polecenia w wierszu poleceń, dla tych samych
danych." Ten test dowodzi tego na poziomie domeny: `uslugi.podatki
.dane_zaliczki` (wołane przez ekran GUI, `gui.polecenia.pobierz_dane_
zaliczki`) musi zwrócić DOKŁADNIE ten sam `WynikMiesiaca`, jaki liczy
`podatki.deklaracja.wylicz_narastajaco` wywołane bezpośrednio z tym
samym `miesiac_startowy`, jakiego używa CLI
(`eliczydlo.__main__._polecenie_podatki_zaliczka`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.bledy import PodatkiError
import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import deklaracja, stawki
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import oznacz_profil_vat, zasiej_zbieg_tytulow


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _przygotuj_dane(conn) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Faktura testowa",
        kwota_netto=Decimal("10000.33"),
        nip_pracodawcow=[],
    )


def test_dane_zaliczki_zgadzaja_sie_co_do_grosza_z_wylicz_narastajaco(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _przygotuj_dane(conn)
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    # Ścieżka "CLI" — dokładnie to, co robi
    # eliczydlo.__main__._polecenie_podatki_zaliczka pod spodem
    # (generuj_wydruk -> wylicz_narastajaco), wołane bezpośrednio z tym
    # samym miesiac_startowy.
    oczekiwany = deklaracja.wylicz_narastajaco(conn, "2026-07", "2026-08")

    assert dane.wynik == oczekiwany
    assert dane.wynik.zaliczka_biezaca == oczekiwany.zaliczka_biezaca
    assert dane.wynik.skladka_zdrowotna_narastajaco == oczekiwany.skladka_zdrowotna_narastajaco

    # Rachunek ręczny z danych testu: jedyny przychód to 10 000,33 zł w sierpniu, bez kosztów, więc dochód
    # narastająco 10 000,33 zł; podstawa zaliczki 10 000 zł (pełne złote); liniowo 19 %: 0,19 × 10 000 = 1 900,00 zł.
    # Lipiec bez przychodu, więc zaliczki należne wcześniej są zerem i zaliczka bieżąca równa się narastającej.
    assert dane.wynik.dochod_narastajaco == Decimal("10000.33")
    assert dane.wynik.zaliczka_narastajaco == Decimal("1900")
    assert dane.wynik.zaliczka_biezaca == Decimal("1900")

    # Wydruk, który zapisuje CLI `podatki zaliczka --miesiac 2026-08`: adapter `zapisz_wydruk_zaliczki` woła
    # `generuj_wydruk` z tymi samymi argumentami. Zaliczka narastająco w wierszu tabeli musi być tą samą kwotą.
    tresc = deklaracja.generuj_wydruk(
        conn,
        miesiac_startowy=cfg.data_rozpoczecia.strftime("%Y-%m"),
        miesiac_docelowy="2026-08",
        dzisiaj=date(2026, 8, 28),
        od_dzialalnosci=cfg.data_rozpoczecia,
        koniec_dzialalnosci=None,
        nip_firmy=cfg.firma_nip,
    )
    wiersz = next(linia for linia in tresc.splitlines() if "Zaliczka narastająco" in linia)
    kwota_z_wydruku = wiersz.rstrip().rstrip("|").split("|")[-1].strip().removesuffix(" zł")
    assert Decimal(kwota_z_wydruku) == dane.wynik.zaliczka_narastajaco


def test_dane_zaliczki_wyjasniaja_zerowe_skladki_spoleczne(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _przygotuj_dane(conn)
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    assert dane.skladki_spoleczne_miesiac == Decimal("0.00")
    # Kwota w zapisie polskim, a w tekście dla człowieka nie ma nazw funkcji z kodu (grawisów).
    assert "0,00 zł" in dane.skladki_spoleczne_wyjasnienie
    assert "`" not in dane.skladki_spoleczne_wyjasnienie
    assert "05 10 00" in dane.skladki_spoleczne_wyjasnienie
    assert "05 10" in dane.kod_tytulu_ubezpieczenia_dra


def test_dane_zaliczki_mikrorachunek_nip_z_konfiguracji(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    _przygotuj_dane(conn)
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    assert dane.mikrorachunek_nip == "1122003017"


def test_dane_zaliczki_rok_bez_stawek_rzuca_blad_czytelny(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Ekran Podatki (GUI) i CLI wołają tę samą funkcję — brak stawki_2028.py
    # ma dawać `podatki.brak_stawek_dla_roku` tu, zanim `deklaracja.wylicz_
    # narastajaco` cokolwiek policzy, niezależnie od tego, czy w KPIR są
    # jakiekolwiek dane dla 2028.
    cfg = _cfg(tmp_path)
    with pytest.raises(PodatkiError, match="2028"):
        uslugi_podatki.dane_zaliczki(cfg, conn, "2028-01")


def test_zero_skladek_z_wakacji_ma_wlasne_zdanie_nie_zbieg():
    # Zero z budżetu (art. 17a) na kodzie 05 10 nie jest zbiegiem tytułów: zdanie mówi o wakacjach.
    # Bez flagi wakacji ten sam kod i zero dalej dają zdanie o zbiegu.
    z_wakacjami = uslugi_podatki._zdanie_o_zerowych_skladkach("051000", Decimal("0"), True)
    zwykle_zero = uslugi_podatki._zdanie_o_zerowych_skladkach("051000", Decimal("0"), False)

    assert "wakacje składkowe" in z_wakacjami
    assert "zbieg" not in z_wakacjami
    assert "Zero to zbieg tytułów" in zwykle_zero


def test_zaliczki_nalezne_wczesniej_sierpien_zero(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # Sierpień to pierwszy miesiąc z przychodem: nie ma zaliczek należnych za
    # poprzednie miesiące, więc zaliczka bieżąca równa się narastającej.
    _przygotuj_dane(conn)
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    assert dane.wynik.zaliczki_nalezne_wczesniej == Decimal("0")
    assert dane.wynik.zaliczka_biezaca == dane.wynik.zaliczka_narastajaco


def test_zastrzezenie_o_skladce_naleznej_idzie_z_domeny_nie_z_okna(tmp_path, conn):
    oznacz_profil_vat(conn, status_vat="niezarejestrowany")
    # GUI nie ma pisać treści prawnych samo: okno
    # podaje/odbiera napisy, nigdy ich nie wylicza). Ostrzeżenie o tym, że
    # składka jest NALEŻNA, a nie zapłacona, musi być tym samym napisem, co
    # w wydruku CLI — inaczej obie powłoki rozjadą się w treści.
    _przygotuj_dane(conn)
    cfg = _cfg(tmp_path)

    dane = uslugi_podatki.dane_zaliczki(cfg, conn, "2026-08")

    assert (
        dane.zastrzezenie_skladka_zdrowotna
        == deklaracja.ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA
    )
    assert "art. 30c" in dane.zastrzezenie_skladka_zdrowotna
    assert (
        dane.zastrzezenie_zaliczki
        == deklaracja.ZASTRZEZENIE_ZALICZKI_NALEZNE_NIE_ZAPLACONE
    )


def _cfg_koniec_w_maju(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 1, 1),
                "data_zakonczenia": date(2026, 5, 31),
                "status_vat": "niezarejestrowany",
            },
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def test_zaliczka_za_niepelny_kwartal_jest_w_miesiacu_3_kwartalu_i_wynosi_950_zl(tmp_path, conn):
    """Liniowy, zaliczki kwartalne, koniec działalności 31.05.2026 (art. 44 ust. 3g pkt 3 i ust. 6 ustawy o PIT).

    Rachunek ręczny: przychód netto kwiecień 2 500 zł + maj 2 500 zł = 5 000 zł dochodu narastająco.
    Pierwszy kwartał bez przychodu, więc zaliczki za poprzednie kwartały są zerem. 19 % × 5 000 zł = 950 zł.
    Zaliczka za II kwartał (kwiecień–maj): 950 zł − 0 zł = 950 zł, okres 2026-06 (miesiąc 3 kwartału), jak
    przy pełnym kwartale; maj nie ma wpłaty. Odliczenie składki zdrowotnej to 0 zł, bo ewidencja wpłat jest pusta."""
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="niezarejestrowany",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=False,
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    for miesiac, dzien in ("2026-04", date(2026, 4, 15)), ("2026-05", date(2026, 5, 15)):
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2026,
            miesiac=miesiac,
            data_zdarzenia=dzien,
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa testowa",
            kwota_netto=Decimal("2500"),
            nip_pracodawcow=[],
        )

    cfg = _cfg_koniec_w_maju(tmp_path)

    assert uslugi_podatki.dane_zaliczki(cfg, conn, "2026-05").wynik.zaliczka_biezaca == Decimal("0")
    assert uslugi_podatki.dane_zaliczki(cfg, conn, "2026-06").wynik.zaliczka_biezaca == Decimal("950")
