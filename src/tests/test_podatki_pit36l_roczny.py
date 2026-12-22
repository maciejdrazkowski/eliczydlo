"""Testy `podatki.pit36l_roczny` — zadanie: dochód roczny z
korektą remanentową (oba znaki), zaliczki zapłacone narastająco, kwota
do dopłaty/zwrotu. Oczekiwane kwoty policzone RĘCZNIE (styl `test_
podatki_deklaracja.py`), nie testowaną funkcją."""

from __future__ import annotations

from eliczydlo.bledy import KpirError, PodatkiError
import re
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import deklaracja, pit36l_roczny, pit36l_xml, pit37, profil as podatki_profil, stawki, wplaty
from tests.conftest import zasiej_zbieg_tytulow
from tests.test_podatki_pit36_roczny import _wynagrodzenie_w_naturze_wpis


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil_liniowy(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date = date(2026, 1, 1),
    obowiazuje_do: date | None = None,
    forma_opodatkowania: str = "liniowy",
    status_vat: str = "czynny",
    czestotliwosc_jpk: str = "miesieczna",
    kod_urzedu_skarbowego: str = "1435",
    nazwa_urzedu: str = "Urząd Skarbowy Warszawa-Śródmieście",
    adres_urzedu: str = "ul. Marszałkowska 100/102",
) -> int:
    """Mirror `_profil_skala` w `test_podatki_pit36_roczny.py` — sam
    kształt, domyślna forma 'liniowy' zamiast 'skala', bo ten plik
    testuje moduł liniowca. Parametry jawne, nie `**nadpisz` (ten sam
    powod co tam)."""
    return podatki_profil.zapisz(
        conn,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
    )


def _zaksieguj_przychod(conn: sqlite3.Connection, miesiac: str, kwota: str, nr: int) -> None:
    kpir_model.zaksieguj_przychod(
        conn,
        rok=int(miesiac[:4]),
        miesiac=miesiac,
        data_zdarzenia=date.fromisoformat(f"{miesiac}-10"),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis=f"Faktura {nr}",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
    )


def test_dochod_roczny_z_korekta_remanentowa_i_zaliczki(conn: sqlite3.Connection):
    rok = 2026
    _profil_liniowy(conn, obowiazuje_od=date(rok, 1, 1))
    # Remanent początkowy 0.
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    # Przychód 10000 zł w styczniu, brak kosztów -> dochód miesiąc 1 = 10000.
    _zaksieguj_przychod(conn, f"{rok}-01", "10000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    # Remanent końcowy 500 -> większy niż początkowy (korekta dodatnia).
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("500")
    )

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.przychod_roczny == Decimal("10000.00")
    assert dane.koszty_roczne == Decimal("0")
    assert dane.korekta_remanentowa == Decimal("500")
    assert dane.dochod_roczny == Decimal("10500.00")

    # Kryterium akceptacji suma dochodu rocznego (bez korekty,
    # czyli przychod - koszty) = suma miesięcznych narastająco (styczeń
    # jedyny miesiąc z ruchem, składka minimum w pozostałych 11 -> nie
    # wpływa na PRZYCHÓD/KOSZTY sumowane tu, tylko na składkę zdrowotną
    # osobno sprawdzaną niżej).
    assert dane.przychod_roczny - dane.koszty_roczne == Decimal("10000.00")

    # Składka zdrowotna, miesiąc po miesiącu. Dwie reguły spotykają się tu
    # naraz i obie przesuwają kwotę, więc rachunek jest rozpisany:
    #
    # * podstawą składki za dany miesiąc jest dochód miesiąca POPRZEDNIEGO
    #   (art. 81 ust. 2c) — jedyny przychód roku wpadł do stycznia, więc
    #   4,9% płaci się w LUTYM, nie w styczniu;
    # * minimum obowiązuje przez rok SKŁADKOWY (1 lutego – 31 stycznia),
    #   więc styczeń 2026 należy jeszcze do roku 2025/2026 i ma minimum
    #   314,96 zł, a nie 432,54 zł.
    #
    # styczeń  — podstawa: grudzień 2025 (0 zł) -> minimum 314,96
    # luty     — podstawa: styczeń (10 000 zł)  -> 4,9% = 490,00
    # III–XII  — podstawa 0 zł, 10 miesięcy po minimum 432,54 = 4 325,40
    oczekiwana_skladka = Decimal("314.96") + Decimal("490.00") + Decimal("432.54") * 10
    assert oczekiwana_skladka == Decimal("5130.36")
    assert dane.skladka_zdrowotna_roczna == oczekiwana_skladka
    # Ewidencja wpłat jest pusta, więc ZAPŁACONO zero — i tyle wolno
    # odliczyć (art. 30c ust. 2 ustawy o PIT). Wcześniej program
    # odliczał tu całą składkę należną mimo braku jakiejkolwiek wpłaty.
    assert dane.skladka_zdrowotna_zaplacona_w_roku == Decimal("0")
    assert dane.odliczenie_skladki_zdrowotnej == Decimal("0")
    # Zaliczki należne policzone, zapłacone zerowe — cały podatek zostaje
    # do dopłaty, zamiast pokazywać zero komuś, kto nic nie wpłacił.
    assert dane.zaliczki_nalezne_rocznie > Decimal("0")
    assert dane.zaliczki_zaplacone_rocznie == Decimal("0")

    assert dane.podstawa_opodatkowania == max(
        dane.dochod_roczny - dane.odliczenie_skladki_zdrowotnej, Decimal("0")
    ).quantize(Decimal("1"))
    assert dane.podatek_nalezny_roczny == (dane.podstawa_opodatkowania * Decimal("0.19")).quantize(
        Decimal("1")
    )
    assert dane.kwota_do_doplaty == dane.podatek_nalezny_roczny - dane.zaliczki_zaplacone_rocznie


def test_dochod_roczny_remanent_poczatkowy_wiekszy_zmniejsza_dochod(conn: sqlite3.Connection):
    _profil_liniowy(conn, obowiazuje_od=date(2026, 1, 1))
    # Rok 2026 (nie 2027, jak poprzednio): rozstrzyganie stawek przez
    # `podatki.stawki.pobierz_modul_stawek(rok)` w `pit36l_roczny.wylicz`
    # wymaga istniejącego modułu stawek dla `rok` — 2027 nie ma jeszcze
    # zakodowanych stawek (`podatki.brak_stawek_dla_roku`, patrz test_podatki_
    # stawki.py). Ten test sprawdza wyłącznie znak korekty remanentowej i
    # dochód roczny, które nie zależą od roku ani od żadnej stawki — wybór
    # 2027 był tu przypadkowy, nie celowy.
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("1000")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "5000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("200")
    )

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.korekta_remanentowa == Decimal("-800")
    assert dane.dochod_roczny == Decimal("5000.00") - Decimal("800")


def test_wylicz_rok_bez_stawek_rzuca_blad_czytelny_przed_remanentem(conn: sqlite3.Connection):
    # Defekt naprawiony: `wylicz` rozstrzyga stawki PRZED
    # odczytem remanentów — brak stawki_2028.py ma dawać BrakStawekDlaRoku
    # Error nawet bez ŻADNYCH danych KPIR zapisanych dla roku 2028 (nie
    # `kpir.rok_niekompletny`, który wymagałby najpierw dotarcia do remanentu).
    with pytest.raises(PodatkiError, match="2028"):
        pit36l_roczny.wylicz(conn, 2028)


def test_wylicz_bez_remanentu_koncowego_rzuca_niekompletny(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(KpirError):
        pit36l_roczny.wylicz(conn, 2026)


def _wiersz_wydruku(wydruk: str, etykieta: str) -> Decimal | None:
    """Kwota z wiersza tabeli wydruku `| **etykieta** | **kwota zł** |`, `None` gdy wiersza nie ma."""
    wynik = re.search(
        rf"^\| \*\*{re.escape(etykieta)}\*\* \| \*\*(-?[\d.]+) zł\*\* \|$", wydruk, re.MULTILINE
    )
    return None if wynik is None else Decimal(wynik.group(1))


def test_formatuj_wydruk_zawiera_kluczowe_kwoty(conn: sqlite3.Connection):
    _profil_liniowy(conn, obowiazuje_od=date(2026, 1, 1))
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "1000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    # Remanent końcowy 200 zł daje korektę +200, więc dochód (1200) różni się od przychodu (1000).
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("200")
    )

    dane = pit36l_roczny.wylicz(conn, rok)
    wydruk = pit36l_roczny.formatuj_wydruk(dane)
    assert "PIT-36L" in wydruk
    # Ręcznie: 1000 + korekta 200 = dochód 1200; podatek 19 % z 1200 = 228 zł; cała kwota to dopłata.
    assert _wiersz_wydruku(wydruk, "Dochód roczny (po korekcie remanentowej)") == Decimal("1200")
    assert _wiersz_wydruku(wydruk, "Podatek należny roczny") == Decimal("228")
    assert _wiersz_wydruku(wydruk, "DOPŁATA do urzędu") == Decimal("228")


def test_wydruk_roczny_nie_nazywa_skladki_zaplacona(conn: sqlite3.Connection):
    _profil_liniowy(conn, obowiazuje_od=date(2026, 1, 1))
    # Ten sam defekt co w wydruku miesięcznym: etykieta mówiła "Zapłacona",
    # a kwota jest składką NALEŻNĄ wyliczoną programem. Tu zastrzeżenie
    # istniało od początku — brakowało tylko zgodnej z nim etykiety.
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "1000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    wydruk = pit36l_roczny.formatuj_wydruk(pit36l_roczny.wylicz(conn, rok))
    assert "Zapłacona składka zdrowotna" not in wydruk
    assert "Składka zdrowotna należna w roku" in wydruk
    assert "porównaj wiersze" in wydruk
    assert "Składka zdrowotna ZAPŁACONA w roku" in wydruk
    assert "Zaliczki zapłacone w ciągu roku" not in wydruk
    assert "Zaliczki należne za rok (narastająco)" in wydruk
    assert "Zaliczki ZAPŁACONE za okresy roku" in wydruk
    # Dwie różne reguły przypisania do roku muszą być nazwane wprost —
    # to jest pułapka przełomu roku, nie szczegół redakcyjny.
    assert "KASOWO" in wydruk
    assert "PER OKRES" in wydruk


def test_wplaty_wchodza_do_zeznania_rocznego_dwiema_roznymi_regulami(
    conn: sqlite3.Connection,
):
    """Składka liczy się KASOWO, zaliczki PER OKRES — i to musi być widać
    na jednym zestawie danych, bo pomylenie tych reguł na przełomie roku
    przenosi kwoty do złego zeznania.

    Scenariusz: obie wpłaty dotyczą OKRESU 2026-12, ale obie wychodzą z
    rachunku w styczniu 2027. Składka nie może wejść do odliczenia za 2026
    (kasowo należy do 2027); zaliczka MUSI wejść do rozliczenia 2026 (jej
    okres to grudzień 2026, termin 20 stycznia)."""
    _profil_liniowy(conn, obowiazuje_od=date(2026, 1, 1))
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "10000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("432.54"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("300.00"),
    )

    dane = pit36l_roczny.wylicz(conn, rok)

    # Składka: przelew ze stycznia 2027 NIE wchodzi do odliczenia za 2026.
    assert dane.skladka_zdrowotna_zaplacona_w_roku == Decimal("0")
    assert dane.odliczenie_skladki_zdrowotnej == Decimal("0")
    # Zaliczka: okres grudzień 2026, więc WCHODZI do rozliczenia za 2026.
    assert dane.zaliczki_zaplacone_rocznie == Decimal("300.00")
    assert dane.kwota_do_doplaty == dane.podatek_nalezny_roczny - Decimal("300.00")


def test_odmawia_dla_roku_z_niezamknietym_miesiacem(conn: sqlite3.Connection):
    """: miesiąc bez wpisów, ale też bez formalnego zamknięcia, nie
    jest miesiącem z zerowym dochodem — jest miesiącem, o którym program
    niczego nie wie. Wcześniej `wylicz` sprawdzał wyłącznie oba
    remanenty (`kpir.rok_niekompletny` wyżej w tym pliku), NIE sprawdzał,
    czy każdy miesiąc jest formalnie zamknięty — rok z dziurą (np.
    zapomnianym czerwcem) przechodził jako kompletny i liczył podatek od
    niepełnej podstawy, cicho. Ten sam defekt, który już naprawił w
    `pit36_roczny` (skala) — tu domykany dla liniowca, formy, którą
    program faktycznie obsługuje i której właściciel używa."""
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "10000.00", 1)
    for m in range(1, 13):
        if m == 6:
            continue
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    with pytest.raises(KpirError, match="2026-06"):
        pit36l_roczny.wylicz(conn, rok)


def test_podatek_nalezny_polowa_zlotego_z_parzystej_podstawy_rozroznia_tryb(conn: sqlite3.Connection):
    """`pit36l_roczny.py` (docstring `wylicz`, sekcja "Zaokrąglenia
    zeznania rocznego") deklaruje DWIE osobne wielkości zaokrąglane
    ROUND_HALF_UP niezależnie:
    `podstawa_opodatkowania` i `podatek_nalezny_roczny`. Ten test celuje
    w DRUGĄ — to jest dosłownie "kwota podatku", ten sam kształt liczby
    co reszta karty.

    Dochód roczny 150,00 zł (jeden wpis przychodu, zero kosztów, zero
    korekty remanentowej, zero zapłaconej składki zdrowotnej) daje
    `podstawa_opodatkowania` = 150 zł BEZ żadnej niejednoznaczności przy
    zaokrąglaniu (150,00 jest już pełną złotówką). Dopiero DRUGIE
    zaokrąglenie ląduje na połówce: 150 * 19% = 28,50 zł — 28 jest
    PARZYSTE, więc ROUND_HALF_UP daje 29 zł, a ROUND_HALF_EVEN dałoby 28
    zł. Wartość dociera tu PRAWDZIWĄ arytmetyką funkcji, nie jako gotowy
    `Decimal` podany prosto do `quantize`."""
    _profil_liniowy(conn, obowiazuje_od=date(2026, 1, 1))
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "150.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("150.00")
    assert dane.odliczenie_skladki_zdrowotnej == Decimal("0")
    assert dane.podstawa_opodatkowania == Decimal("150")
    assert dane.podatek_nalezny_roczny == Decimal("29")


def test_pit36l_nie_laczy_dochodu_z_pracy(conn: sqlite3.Connection):
    """Liniowy PIT-36L nie ma pozycji na dochód z umowy o pracę: wpis PIT-11 na
    50 000 zł nie zmienia ani podstawy, ani podatku, ani kwoty do zapłaty.
    Dochód z pracy wchodzi do PIT-36 na skali i do daniny (art. 30h)."""
    rok = 2026
    _profil_liniowy(conn, obowiazuje_od=date(rok, 1, 1))
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "60000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )
    przed = pit36l_roczny.wylicz(conn, rok)

    pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal("50000"),
        koszty_uzyskania=Decimal("0"),
        dochod=Decimal("50000"),
        zaliczka=Decimal("2400"),
        skladki_spoleczne=Decimal("0"),
        dzisiaj=date(2030, 1, 1),
    )
    po = pit36l_roczny.wylicz(conn, rok)

    assert przed.podstawa_opodatkowania == Decimal("60000")
    assert przed.podatek_nalezny_roczny == Decimal("11400")
    assert po.podstawa_opodatkowania == przed.podstawa_opodatkowania
    assert po.podatek_nalezny_roczny == przed.podatek_nalezny_roczny
    assert po.kwota_do_doplaty == przed.kwota_do_doplaty


def test_odmawia_dla_roku_o_formie_mieszanej(conn: sqlite3.Connection):
    """Rok mieszany jest osiągalny przez PRAWDZIWY mechanizm profilu —
    bez tej bramki `wylicz` policzyłby CAŁY rok płaską stawką 19%,
    także miesiące, które faktycznie były na skali. Ten sam wzorzec
    bramki co `pit36_roczny.wylicz`/`skladka_roczna.wylicz`/`danina_
    solidarnosciowa.wylicz` (te trzy już odmawiają dla roku niejednolitego,
    test mirror `test_odmawia_dla_roku_o_formie_mieszanej` w
    `test_podatki_pit36_roczny.py`) — ten moduł był jedynym z czterech
    bez niej."""
    rok = 2026
    _profil_liniowy(conn, obowiazuje_od=date(rok, 1, 1))
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(rok, 7, 1),
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    with pytest.raises(PodatkiError) as wyjatek:
        pit36l_roczny.wylicz(conn, rok)
    assert "liniowy" in str(wyjatek.value)
    assert "skala" in str(wyjatek.value)


def test_liczy_normalnie_dla_roku_jednolicie_liniowego(conn: sqlite3.Connection):
    """Kontrapunkt do testu wyżej: bramka formy nie ma być bezwarunkowym
    `raise` — rok z profilem zapisanym WPROST jako jednolicie 'liniowy'
    przez cały okres ma nadal liczyć się normalnie. Profil zapisany
    jawnie (nie domyślny fallback 'liniowy' przy braku profilu w ogóle,
    którego używają pozostałe testy w tym pliku) — to inna ścieżka kodu
    (`deklaracja.forma_na_dzien` -> `podatki_profil.obowiazujacy` zamiast
    `except` odmowy `podatki.brak_profilu`), więc zasługuje na własny dowód, że bramka
    ją przepuszcza. 50000 * 19% = 9500 dokładnie — bez połówki grosza,
    żeby wynik nie zależał od trybu zaokrąglenia (patrz)."""
    rok = 2026
    _profil_liniowy(conn, obowiazuje_od=date(rok, 1, 1))
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("50000.00")
    assert dane.podstawa_opodatkowania == Decimal("50000")
    assert dane.podatek_nalezny_roczny == Decimal("9500")


def test_bez_profilu_odmawia_kodem_brak_profilu(conn: sqlite3.Connection):
    """Bez profilu na grudzień roku PIT-36L program nie zakłada liniowego:
    odmowa kodem `podatki.brak_profilu`."""
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0")
    )
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0")
    )

    with pytest.raises(PodatkiError) as blad:
        pit36l_roczny.wylicz(conn, rok)

    assert blad.value.kod == "podatki.brak_profilu"


def test_wynagrodzenie_w_naturze_zdejmuje_koszt_w_zaliczce_podstawie_skladki_i_zeznaniu(conn: sqlite3.Connection):
    """Liniowiec, styczeń: przychód 50 000 zł, wynagrodzenie 4 826 zł w całości w naturze (kol. 14 i 16).
    Koszt do dochodu 0 + 0 + 4 826 − 4 826 = 0 (objaśnienie 22 pkt 2 lit. b DU/2025/1299), więc dochód
    stycznia 50 000 zł, podstawa składki za luty 50 000 zł, zaliczka za styczeń 19 % × 50 000 = 9 500 zł.
    Zeznanie: koszty roczne 0, dochód roczny 50 000 zł. Przed poprawką koszt miesiąca liczył naturę
    (4 826 zł): dochód 45 174 zł, zaliczka 19 % × 45 174 = 8 583,06, czyli 8 583 zł, a zeznanie kończyło się
    AssertionError „Rozjazd kosztów”."""
    rok = 2026
    _profil_liniowy(conn, obowiazuje_od=date(rok, 1, 1))
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _wynagrodzenie_w_naturze_wpis(conn, rok, f"{rok}-01", "4826.00")

    assert deklaracja.dochod_podstawy_skladki(conn, f"{rok}-01") == Decimal("50000")
    wynik = deklaracja.wylicz_narastajaco(
        conn, f"{rok}-01", f"{rok}-01", rok=rok, od_dzialalnosci=date(2020, 1, 1)
    )
    assert wynik.zaliczka_biezaca == Decimal("9500")

    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.koszty_roczne == Decimal("0")
    assert dane.dochod_roczny == Decimal("50000.00")


def test_wydruk_nadplaty_pokazuje_zwrot_z_reczna_kwota(conn: sqlite3.Connection):
    # Przychód 1000 zł: podatek 19 % = 190 zł. Zaliczka za marzec wpłacona 250 zł przewyższa podatek,
    # więc zwrot to 250 − 190 = 60 zł. Wiersz kierunku musi mówić NADPŁATA, a nie DOPŁATA.
    _profil_liniowy(conn, obowiazuje_od=date(2026, 1, 1))
    rok = 2026
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "1000.00", 1)
    for m in range(1, 13):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal("0"))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("250"),
    )

    wydruk = pit36l_roczny.formatuj_wydruk(pit36l_roczny.wylicz(conn, rok))

    assert _wiersz_wydruku(wydruk, "NADPŁATA (zwrot)") == Decimal("60")
    assert _wiersz_wydruku(wydruk, "Podatek należny roczny") == Decimal("190")


def _zakoncz_dzialalnosc(conn: sqlite3.Connection, rok: int, dzien_zakonczenia: date) -> None:
    """Miesiące do miesiąca zakończenia zamknięte, spis zakończenia na ten dzień z pustą listą pozycji."""
    for m in range(1, dzien_zakonczenia.month + 1):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=rok,
        data_spisu=dzien_zakonczenia,
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({dzien_zakonczenia}),
        ze_spisu_zakonczenia=True,
    )


def test_zdrowotna_za_czerwiec_zaplacona_w_lipcu_odlicza_sie_przy_koncu_30_06(conn: sqlite3.Connection):
    """Uwaga 2 (recenzja W44): przebieg kończy się miesiącem remanentu (30.06), ale składka zdrowotna
    liczy się KASOWO do 31.12 (art. 30c ust. 2 ustawy o PIT: „składki [...] zapłacone w roku podatkowym”).
    Ręcznie: przychód 50 000 zł bez kosztów i korekty; zdrowotna za czerwiec 1 000 zł zapłacona 20.07.2026,
    odliczenie 1 000 zł, podstawa 49 000 zł, podatek 19 % = 9 310 zł, do dopłaty 9 310 zł.
    Przed poprawką wpłata z lipca wypadała: odliczenie 0, podatek 9 500 zł."""
    rok = 2026
    _profil_liniowy(conn, obowiazuje_od=date(rok, 1, 1))
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zakoncz_dzialalnosc(conn, rok, date(rok, 6, 30))
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 7, 20),
        okres="2026-06",
        kwota=Decimal("1000"),
    )

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.skladka_zdrowotna_zaplacona_w_roku == Decimal("1000")
    assert dane.odliczenie_skladki_zdrowotnej == Decimal("1000")
    assert dane.podatek_nalezny_roczny == Decimal("9310")
    assert dane.kwota_do_doplaty == Decimal("9310")


def test_kwartalna_zaliczka_za_niepelny_kwartal_i_wplata_za_drugi_kwartal_w_lipcu(conn: sqlite3.Connection):
    """Uwaga 2 (recenzja W44): zaliczki kwartalne (art. 44 ust. 3g), koniec działalności 31.05 w środku II kwartału.
    Przychód: 10 000 zł w stycznia, 5 000 zł w kwietniu. Zaliczka za I kwartał: 19 % × 10 000 = 1 900 zł (okres 2026-03,
    wpłacona 20.04). Narastająco do 31.05: 19 % × 15 000 = 2 850 zł; zaliczka za niepełny II kwartał (kwiecień–maj)
    2 850 − 1 900 = 950 zł (okres 2026-06, wpłacona 20.07). Razem należne 2 850 zł, zapłacone 2 850 zł, do dopłaty 0 zł.
    Przed poprawką należne 1 900 zł (zaliczka niepełnego kwartału nie wchodziła), a wpłata za okres 2026-06 była
    odcięta: zapłacone 1 900, do dopłaty 950 zł."""
    rok = 2026
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=False,
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "10000.00", 1)
    _zaksieguj_przychod(conn, f"{rok}-04", "5000.00", 2)
    _zakoncz_dzialalnosc(conn, rok, date(rok, 5, 31))
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 4, 20), okres="2026-03", kwota=Decimal("1900")
    )
    wplaty.zapisz(
        conn, rodzaj=wplaty.RODZAJ_ZALICZKA_PIT, data_wplaty=date(2026, 7, 20), okres="2026-06", kwota=Decimal("950")
    )
    od = date(rok, 1, 1)

    dane = pit36l_roczny.wylicz(conn, rok, od_dzialalnosci=od)

    assert dane.zaliczki_nalezne_rocznie == Decimal("2850")
    assert dane.zaliczki_zaplacone_rocznie == Decimal("2850")
    assert dane.podatek_nalezny_roczny == Decimal("2850")
    assert dane.kwota_do_doplaty == Decimal("0")
    # Wiersze XML: należna 950 za maj (zamknięty kwartał), zapłacona 950 w czerwcu (okres 2026-06).
    wiersze = {z.miesiac: z for z in pit36l_xml.zaliczki_miesieczne(conn, rok, od_dzialalnosci=od)}
    assert wiersze[3].nalezna == Decimal("1900")
    assert wiersze[3].zaplacona == Decimal("1900")
    assert wiersze[5].nalezna == Decimal("950")
    assert wiersze[6].nalezna == Decimal("0")
    assert wiersze[6].zaplacona == Decimal("950")
    assert sum(z.nalezna for z in wiersze.values()) == dane.zaliczki_nalezne_rocznie
    assert sum(z.zaplacona for z in wiersze.values()) == dane.zaliczki_zaplacone_rocznie
