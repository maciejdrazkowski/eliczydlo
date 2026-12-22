"""Testy `podatki.danina_solidarnosciowa`: 4% nadwyżki podstawy ponad 1 000 000 zł.

Podstawa to suma dochodu z działalności (PIT-36 albo PIT-36L) i dochodu z
PIT-11 po odliczeniu składek społecznych, zaokrąglona RAZ do pełnych złotych
(art. 63 § 1 ustawy Ordynacja podatkowa). Oczekiwane kwoty policzone RĘCZNIE
w komentarzach, nie testowaną funkcją. Składki w PIT-11 to dane wejściowe
testu, a nie wyliczenie programu."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError, PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import danina_solidarnosciowa, pit36_roczny, pit37
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from tests.conftest import zasiej_zbieg_tytulow, zasiej_zus_wlasciciela

#: Data „dzisiaj” dla zapisu informacji PIT-11 (programu nie wolno czytać zegara
#: w testach). Musi być późniejsza niż każdy rok, za który wpisujemy PIT-11.
DZISIAJ = date(2030, 1, 1)
NIP_PRACODAWCY = "5252248481"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    yield polaczenie
    polaczenie.close()


def _profil(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date = date(2026, 1, 1),
    obowiazuje_do: date | None = None,
    forma_opodatkowania: str = "skala",
    status_vat: str = "czynny",
    czestotliwosc_jpk: str = "miesieczna",
    kod_urzedu_skarbowego: str = "1435",
    nazwa_urzedu: str = "Urząd Skarbowy Warszawa-Śródmieście",
    adres_urzedu: str = "ul. Marszałkowska 100/102",
) -> int:
    return podatki_profil.zapisz(
        conn,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=False,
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


def _remanent_poczatkowy(conn: sqlite3.Connection, rok: int, *, wartosc: str = "0") -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal(wartosc)
    )


def _zamknij_rok(
    conn: sqlite3.Connection,
    rok: int,
    *,
    remanent_koncowy: str = "0",
    pomin_miesiac: int | None = None,
) -> None:
    for m in range(1, 13):
        if m == pomin_miesiac:
            continue
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal(remanent_koncowy)
    )


def _wplac_zdrowotna(conn: sqlite3.Connection, rok: int, kwota_miesieczna: str) -> None:
    """Składka zdrowotna za każdy miesiąc roku, wpłacona 20. dnia tego
    samego miesiąca. Wpłaty roku `rok` wchodzą do odliczenia tego roku
    (składka zapłacona w roku podatkowym)."""
    for m in range(1, 13):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            data_wplaty=date(rok, m, 20),
            okres=f"{rok}-{m:02d}",
            kwota=Decimal(kwota_miesieczna),
        )


def _rok_dzialalnosci(
    conn: sqlite3.Connection,
    rok: int,
    *,
    forma: str = "skala",
    przychod: str = "1300000.00",
) -> None:
    """Rok z jednym przychodem z działalności, bez remanentów i bez składek
    z działalności (zbieg 05 10 z fixture `conn`)."""
    _profil(conn, forma_opodatkowania=forma)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", przychod, 1)
    _zamknij_rok(conn, rok)


def _umowa_pit11(
    conn: sqlite3.Connection,
    rok: int,
    *,
    dochod: str = "100000.00",
    skladki: str = "10000.00",
    koszty: str = "0.00",
    rodzaj: str = "PIT-11",
    zrodlo: str = "stosunek_pracy",
    platnik: str = "Pracodawca Testowy sp. z o.o.",
    nip: str = NIP_PRACODAWCY,
) -> int:
    """Wpis PIT-11 od płatnika: kwoty jak na dokumencie (test podaje je wprost)."""
    dochod_d = Decimal(dochod)
    koszty_d = Decimal(koszty)
    return pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji=rodzaj,
        platnik_nazwa=platnik,
        platnik_nip=nip,
        zrodlo=zrodlo,
        przychod=dochod_d + koszty_d,
        koszty_uzyskania=koszty_d,
        dochod=dochod_d,
        zaliczka=Decimal("11000.00"),
        skladki_spoleczne=Decimal(skladki),
        dzisiaj=DZISIAJ,
    )


# --- stan normalny: "nie należy się" -------------------------------------


def test_ponizej_progu_danina_nie_jest_nalezna(conn: sqlite3.Connection):
    """Działalność 50 000 zł i umowa 100 000 zł minus składki 10 000 zł.
    Ręcznie: 50 000 + 90 000 = 140 000; poniżej progu 1 000 000 zł."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="50000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_dzialalnosci == Decimal("50000")
    assert dane.podstawa_pit11 == Decimal("90000.00")
    assert dane.podstawa_zrodlowa == Decimal("140000")
    assert dane.nadwyzka == Decimal("0")
    assert dane.czy_nalezna is False


def test_ponizej_progu_wydruk_mowi_wprost_ze_nie_nalezna(conn: sqlite3.Connection):
    """Milcząca funkcja zwracająca zero jest nie do odróżnienia od
    funkcji, która się nie policzyła. Wydruk ma to nazwać i pokazać obie
    części podstawy."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="50000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    assert "NIE JEST należna" in wydruk
    assert "140000" in wydruk
    assert "1000000" in wydruk
    assert "Dochód z PIT-11" in wydruk
    assert "Dochód z działalności" in wydruk


# --- stan normalny: danina należna, obie formy ----------------------------


@pytest.mark.parametrize("forma", ["skala", "liniowy"])
def test_powyzej_progu_liczy_4_procent_nadwyzki(conn: sqlite3.Connection, forma: str):
    """Działalność 1 300 000 zł i PIT-11 90 000 zł (100 000 minus 10 000).
    Stawka i próg: art. 30h ust. 1 i 2 ustawy o PIT (Dz.U. 2026 poz. 592, t.j.):
    „w wysokości 4 % podstawy obliczenia tej daniny"; „Podstawę obliczenia
    daniny solidarnościowej stanowi nadwyżka ponad 1 000 000 zł sumy dochodów
    podlegających opodatkowaniu na zasadach określonych w art. 27 ust. 1, 9 i 9a,
    art. 30b, art. 30c oraz art. 30f po ich pomniejszeniu o: 1) kwoty składek, o
    których mowa w art. 26 ust. 1 pkt 2 i 2a (...)". Ręcznie: 1 300 000 + 90 000
    = 1 390 000; nadwyżka 390 000; 390 000 x 4% = 15 600 zł (bez reszty).
    Na liniowym bez wpłaconej składki zdrowotnej podstawa działalności = dochód."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, forma=forma, przychod="1300000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == forma
    assert dane.podstawa_zrodlowa == Decimal("1390000")
    assert dane.nadwyzka == Decimal("390000")
    assert dane.danina_nalezna == Decimal("15600")
    assert dane.czy_nalezna is True


def test_powyzej_progu_wydruk_pokazuje_kwote_i_oba_skladniki(conn: sqlite3.Connection):
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    assert "NALEŻNA" in wydruk
    assert "15600 zł" in wydruk
    assert "390000" in wydruk
    assert "Dochód z działalności" in wydruk
    assert "Dochód z PIT-11" in wydruk
    assert "Suma przed zaokrągleniem" in wydruk


# --- numeryczne efekty z zadania: działalność liniowa 700 000 + umowa --------


@pytest.mark.parametrize("forma", ["liniowy", "skala"])
def test_dzialalnosc_700000_i_umowa_400000_minus_skladki(conn: sqlite3.Connection, forma: str):
    """Działalność 700 000 zł, umowa o pracę 400 000 zł z PIT-11, składki
    społeczne z PIT-11 54 840 zł (dane wejściowe testu).
    Ręcznie: 700 000 + (400 000 - 54 840) = 700 000 + 345 160 = 1 045 160;
    nadwyżka 45 160; 45 160 x 4% = 1 806,40, do pełnych złotych 1 806. Ta sama kwota na obu formach,
    bo składnik z PIT-11 jest zawsze skalą."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, forma=forma, przychod="700000.00")
    _umowa_pit11(conn, rok, dochod="400000.00", skladki="54840.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.podstawa_dzialalnosci == Decimal("700000")
    assert dane.podstawa_pit11 == Decimal("345160.00")
    assert dane.podstawa_zrodlowa == Decimal("1045160")
    assert dane.nadwyzka == Decimal("45160")
    assert dane.danina_nalezna == Decimal("1806")


def test_sumuje_wszystkie_wpisy_pit11_z_roznych_zrodel(conn: sqlite3.Connection):
    """Dwa wpisy: umowa o pracę 60 000 - 6 000 i inne źródło (PIT-11A, np. zasiłek
    z ZUS) 40 000 - 4 000. Ręcznie: 54 000 + 36 000 = 90 000. Działalność
    1 300 000 + 90 000 = 1 390 000; danina 15 600,00."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(conn, rok, dochod="60000.00", skladki="6000.00")
    _umowa_pit11(
        conn,
        rok,
        dochod="40000.00",
        skladki="4000.00",
        rodzaj="PIT-11A",
        zrodlo="inne_zrodla",
        platnik="ZUS",
        nip="1070000434",
    )

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.podstawa_pit11 == Decimal("90000.00")
    assert dane.danina_nalezna == Decimal("15600")


def test_pit11a_i_pit40a_od_tego_samego_platnika_wchodza_do_sumy_osobno(
    conn: sqlite3.Connection,
):
    """Płatnik o NIP 1070000434 wystawia PIT-11A (dochód 40 000 minus składki 4 000)
    i PIT-40A (dochód 20 000, bez składek). Umowa o pracę PIT-11: 100 000 minus
    składki 10 000. Art. 30h ust. 2 w zw. z art. 27 ust. 1 i art. 9 ust. 1a ustawy o PIT
    (Dz.U. 2026 poz. 592): suma dochodów ze wszystkich źródeł. Każdy wpis wchodzi
    osobno; program nie wykrywa powtórzeń (to jest zastrzeżenie w wydruku).
    Ręcznie: 90 000 + 36 000 + 20 000 = 146 000; działalność 1 300 000 + 146 000 =
    1 446 000; nadwyżka 446 000; 446 000 x 4% = 17 840,00."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(conn, rok)
    _umowa_pit11(
        conn,
        rok,
        dochod="40000.00",
        skladki="4000.00",
        rodzaj="PIT-11A",
        zrodlo="inne_zrodla",
        platnik="ZUS",
        nip="1070000434",
    )
    _umowa_pit11(
        conn,
        rok,
        dochod="20000.00",
        skladki="0.00",
        rodzaj="PIT-40A",
        zrodlo="emerytura_renta",
        platnik="ZUS",
        nip="1070000434",
    )

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.podstawa_pit11 == Decimal("146000.00")
    assert dane.danina_nalezna == Decimal("17840")


# --- zaokrąglenie: suma raz, do pełnych złotych ----------------------------
# art. 63 § 1 Ordynacji podatkowej (Dz.U. 2026 poz. 622, t.j.): „Podstawy
# opodatkowania, kwoty podatków (...) zaokrągla się do pełnych złotych w ten
# sposób, że końcówki kwot wynoszące mniej niż 50 groszy pomija się, a końcówki
# kwot wynoszące 50 i więcej groszy podwyższa się do pełnych złotych"; do daniny
# stosuje go art. 30i ust. 1 ustawy o PIT (Dz.U. 2026 poz. 592, t.j.): „Do daniny
# solidarnościowej stosuje się odpowiednio przepisy Ordynacji podatkowej".


@pytest.mark.parametrize(
    ("dochod", "skladki", "podstawa"),
    [
        # 1 000 000 + 1 000,50 = 1 001 000,50: połówka w górę, do 1 001 001.
        ("1000.70", "0.20", Decimal("1001001")),
        # 1 000 000 + 1 000,49 = 1 001 000,49: w dół, do 1 001 000.
        ("1000.69", "0.20", Decimal("1001000")),
    ],
)
def test_suma_zaokraglana_raz_polowka_w_gore(
    conn: sqlite3.Connection,
    dochod: str,
    skladki: str,
    podstawa: Decimal,
):
    """Zaokrąglenie dotyczy SUMY, nie składników. Przy połówce grosza
    ROUND_HALF_UP idzie w górę; ROUND_HALF_EVEN dałby 1 001 000 zamiast 1 001 001.
    Test sprawdza PODSTAWĘ; kwotę daniny z tych wariantów pilnuje test
    zaokrąglenia daniny poniżej.
    Ręcznie: 1 000 000 + (1 000,70 - 0,20) = 1 001 000,50, w górę do 1 001 001."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1000000.00")
    _umowa_pit11(conn, rok, dochod=dochod, skladki=skladki)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.podstawa_zrodlowa == podstawa


def test_liniowa_suma_zaokraglana_raz_grosze_w_obu_skladnikach(conn: sqlite3.Connection):
    """Na liniowym grosze są w obu składnikach naraz: z działalności (1 000 000,50)
    i z PIT-11 (1 000,70 - 0,20 = 1 000,50). Podstawę zaokrągla się RAZ, z sumy.
    Ręcznie: 1 000 000,50 + 1 000,50 = 1 001 001,00, więc 1 001 001. Zaokrąglenie
    składników osobno dałoby 1 000 001 + 1 001 = 1 001 002 (ROUND_HALF_UP na każdym).
    Forma liniowa, bo tylko na niej program liczy sumę z dwóch zaokrągleń osobno
    (na skali podstawę PIT-36 zaokrągla już wcześniej, z sumy)."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, forma="liniowy", przychod="1000000.50")
    _umowa_pit11(conn, rok, dochod="1000.70", skladki="0.20")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.podstawa_dzialalnosci == Decimal("1000000.50")
    assert dane.podstawa_pit11 == Decimal("1000.50")
    assert dane.podstawa_zrodlowa == Decimal("1001001")


@pytest.mark.parametrize(
    ("nadwyzka", "danina"),
    [
        # 12 x 4% = 0,48 zł: do pełnych złotych w dół. Obcięcie do złotych (floor)
        # dałoby to samo, więc przypadek sam tego nie rozróżnia.
        (12, Decimal("0")),
        # 13 x 4% = 0,52 zł: w górę do 1 zł (art. 63 § 1 OP). Wynik z groszami
        # (0,52) i obcięciem do złotych (0) dałby co innego; zaokrąglenie daje 1.
        (13, Decimal("1")),
        # 37 x 4% = 1,48 zł: do 1 zł.
        (37, Decimal("1")),
    ],
)
def test_danina_zaokraglana_do_zlotych_w_gore_od_polowy(
    conn: sqlite3.Connection, nadwyzka: int, danina: Decimal
):
    """Kwota daniny (nie tylko podstawa) idzie do pełnych złotych: art. 30i
    ust. 1 ustawy o PIT (Dz.U. 2026 poz. 592): „Do daniny solidarnościowej
    stosuje się odpowiednio przepisy Ordynacji podatkowej", a w niej art. 63 § 1
    (Dz.U. 2026 poz. 622): „kwoty podatków (...) zaokrągla się do pełnych złotych
    w ten sposób, że końcówki kwot wynoszące mniej niż 50 groszy pomija się,
    a końcówki kwot wynoszące 50 i więcej groszy podwyższa się do pełnych
    złotych". Podstawa 1 000 000 + nadwyżka."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod=str(1000000 + nadwyzka) + ".00")
    _umowa_pit11(conn, rok, dochod="0.00", skladki="0.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.nadwyzka == Decimal(nadwyzka)
    assert dane.danina_nalezna == danina


def test_nadwyzka_dajaca_zero_po_zaokragleniu_nie_mowi_ze_prog_nieprzekroczony(conn: sqlite3.Connection):
    """Podstawa 1 000 012 zł: nadwyżka 12 zł, 4% = 0,48 zł, w dół do 0 zł (art. 63 § 1 OP).
    Wydruk i rozstrzygnięcie nie mogą twierdzić, że podstawa nie przekracza progu."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1000012.00")
    _umowa_pit11(conn, rok, dochod="0.00", skladki="0.00")

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = " ".join(danina_solidarnosciowa.formatuj_wydruk(dane).split())

    assert dane.nadwyzka == Decimal("12")
    assert dane.danina_nalezna == Decimal("0")
    assert "NIE PRZEKRACZA" not in wydruk
    assert "PRZEKRACZA próg" in wydruk
    assert "nie przekracza" not in danina_solidarnosciowa.rozstrzygniecie(dane)
    assert "przekracza próg o 12 zł" in danina_solidarnosciowa.rozstrzygniecie(dane)


# --- odmowy: PIT-11 przy zbiegu tytułów ------------------------------------


def test_odmawia_gdy_zbieg_bez_pit11_nie_podaje_zera(conn: sqlite3.Connection):
    """Zbieg 05 10 w roku bez PIT-11 z umowy: odmowa z kodem, nie zero.
    Zero byłoby zaniżeniem o dochód z umowy."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")

    with pytest.raises(PodatkiError) as blad:
        danina_solidarnosciowa.wylicz(conn, rok)

    assert blad.value.kod == "podatki.brak_pit11_umowa_o_prace"


def test_odmawia_gdy_jest_tylko_emerytura_bez_umowy_o_prace(conn: sqlite3.Connection):
    """PIT-40A (emerytura) nie zastępuje PIT-11 z umowy o pracę: zbieg wymaga
    dochodu z umowy."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(
        conn,
        rok,
        rodzaj="PIT-40A",
        zrodlo="emerytura_renta",
        platnik="ZUS",
        nip="1070000434",
    )

    with pytest.raises(PodatkiError) as blad:
        danina_solidarnosciowa.wylicz(conn, rok)

    assert blad.value.kod == "podatki.brak_pit11_umowa_o_prace"


def test_odmawia_przy_ujemnym_dochodzie_pit11(conn: sqlite3.Connection):
    """Strata w PIT-11 nie ma miejsca w podstawie daniny za ten rok: program
    nie wie, jak ją ująć, więc odmawia."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(conn, rok, dochod="-500.00", koszty="500.00", skladki="0.00")

    with pytest.raises(PodatkiError) as blad:
        danina_solidarnosciowa.wylicz(conn, rok)

    assert blad.value.kod == "podatki.pit11_dochod_ujemny"


# --- odmowy: rok o formie niejednolitej, kompletność i stawki --------------


def test_odmawia_dla_roku_o_formie_mieszanej(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(rok, 7, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
    )
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)
    _umowa_pit11(conn, rok)

    with pytest.raises(PodatkiError) as wyjatek:
        danina_solidarnosciowa.wylicz(conn, rok)
    assert "skala" in str(wyjatek.value)
    assert "liniowy" in str(wyjatek.value)


def test_odmawia_dla_roku_na_ryczalcie(conn: sqlite3.Connection):
    """Forma JEDNOLITA przez cały rok, ale inna niż skala/liniowy: danina
    liczy tylko te dwie z art. 30h ust. 2, więc ryczałt odmawia."""
    rok = 2026
    _profil(conn, forma_opodatkowania="ryczalt")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(PodatkiError, match="ryczalt"):
        danina_solidarnosciowa.wylicz(conn, rok)


def test_odmawia_dla_roku_z_niezamknietym_miesiacem(conn: sqlite3.Connection):
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok, pomin_miesiac=6)

    with pytest.raises(KpirError, match="2026-06"):
        danina_solidarnosciowa.wylicz(conn, rok)


def test_odmawia_dla_roku_bez_modulu_stawek(conn: sqlite3.Connection):
    with pytest.raises(PodatkiError, match="2028"):
        danina_solidarnosciowa.wylicz(conn, 2028)


def test_stawki_sprawdzane_przed_kompletnoscia(conn: sqlite3.Connection):
    """Ten sam porządek odmów co `pit36_roczny.wylicz`: brak modułu stawek ma
    przebić się PRZED odczytem remanentów, nawet gdy baza jest pusta."""
    with pytest.raises(PodatkiError):
        danina_solidarnosciowa.wylicz(conn, 2028)


# --- spójność z pit36_roczny i brak dubla z PIT-11 --------------------------


def test_podstawa_dzialalnosci_to_dokladnie_dochod_z_pit36_roczny(conn: sqlite3.Connection):
    """Jedno źródło liczby dla działalności: podstawa daniny na skali to podstawa PIT-36,
    a część z działalności to ta podstawa minus PIT-11, z tego samego odczytu co PIT-36. Bez składek
    i straty ta część równa się `dochod_dzialalnosci` z PIT-36 (przy składkach przewyższających
    działalność jest ujemna, zob. test_danina_2027_skladki_odejmowane_od_sumy_z_pit11)."""
    rok = 2026
    _profil(conn, forma_opodatkowania="skala")
    _remanent_poczatkowy(conn, rok, wartosc="1000")
    _zaksieguj_przychod(conn, f"{rok}-01", "1300000.00", 1)
    _zamknij_rok(conn, rok, remanent_koncowy="200")
    _umowa_pit11(conn, rok)

    dane_pit36 = pit36_roczny.wylicz(conn, rok)
    dane_danina = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane_danina.podstawa_dzialalnosci == dane_pit36.dochod_dzialalnosci
    assert dane_danina.podstawa_zrodlowa == dane_pit36.podstawa_opodatkowania


def test_pit36_roczny_nie_liczy_pracy_podwojnie(conn: sqlite3.Connection):
    """PIT-36 dodaje PIT-11 dokładnie raz: 1 300 000 zł działalności plus 90 000 zł
    z umowy o pracę (`_umowa_pit11`) daje 1 390 000 zł. Podwójne liczenie dałoby
    1 480 000 zł i zawyżyłoby podatek oraz daninę."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(conn, rok)

    assert pit36_roczny.wylicz(conn, rok).podstawa_opodatkowania == Decimal("1390000")


# --- rok 2027: podstawa po Dz.U. 2026 poz. 1585 (art. 30h ust. 2 i 2a) ------


def test_skala_2027_wplaty_zdrowotnej_nie_pomniejszaja_podstawy_daniny(conn: sqlite3.Connection):
    """Od daniny za rok 2027 katalog pomniejszeń jest zamknięty (ust. 2a).
    Składka zdrowotna z art. 30c ust. 2 pkt 2 dotyczy dochodu liniowego,
    program jej na skali nie odlicza. Wpłacone 18 000 zł nie zmienia podstawy.
    Ręcznie: 1 200 000 + 90 000 = 1 290 000; 290 000 x 4% = 11 600,00."""
    rok = 2027
    _rok_dzialalnosci(conn, rok, przychod="1200000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_dzialalnosci == Decimal("1200000")
    assert dane.podstawa_zrodlowa == Decimal("1290000")
    assert dane.nadwyzka == Decimal("290000")
    assert dane.danina_nalezna == Decimal("11600")


def test_skala_2026_wplaty_zdrowotnej_nie_pomniejszaja_podstawy_daniny(conn: sqlite3.Connection):
    """Ten sam przepis co dla 2027: składka z art. 30c ust. 2 pkt 2 lit. a
    dotyczy tylko działalności liniowej, więc na skali w 2026 też nic nie
    odlicza. Ręcznie: 1 200 000 + 90 000 = 1 290 000; 290 000 x 4% = 11 600,00."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1200000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "skala"
    assert dane.podstawa_dzialalnosci == Decimal("1200000")
    assert dane.podstawa_zrodlowa == Decimal("1290000")
    assert dane.danina_nalezna == Decimal("11600")


def test_liniowy_2026_odlicza_zdrowotna_tylko_do_limitu_art_30c_ust_2_pkt_2(conn: sqlite3.Connection):
    """Składka zapłacona 18 000 zł, limit roczny 14 100 zł (rok 2026).
    Ręcznie: działalność 1 200 000 - 14 100 = 1 185 900; z PIT-11 90 000:
    1 275 900; nadwyżka 275 900; danina 275 900 x 4% = 11 036,00.
    Odliczenie całej wpłaty dałoby 11 072,00, więc test rozstrzyga limit."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, forma="liniowy", przychod="1200000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "liniowy"
    assert dane.podstawa_dzialalnosci == Decimal("1185900")
    assert dane.podstawa_zrodlowa == Decimal("1275900")
    assert dane.nadwyzka == Decimal("275900")
    assert dane.danina_nalezna == Decimal("11036")


def test_liniowy_2027_odlicza_zdrowotna_do_limitu_2027(conn: sqlite3.Connection):
    """Ten sam scenariusz co dla 2026, limit roczny 15 100 zł z rejestru (2027).
    Ręcznie: 1 200 000 - 15 100 = 1 184 900; z PIT-11 90 000: 1 274 900;
    nadwyżka 274 900; danina 274 900 x 4% = 10 996,00."""
    rok = 2027
    _rok_dzialalnosci(conn, rok, forma="liniowy", przychod="1200000.00")
    _wplac_zdrowotna(conn, rok, "1500.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)

    assert dane.forma == "liniowy"
    assert dane.podstawa_dzialalnosci == Decimal("1184900")
    assert dane.podstawa_zrodlowa == Decimal("1274900")
    assert dane.nadwyzka == Decimal("274900")
    assert dane.danina_nalezna == Decimal("10996")


# --- wydruk: pozycje z kierunkiem błędu, bez zastrzeżenia o umowie ----------


def _punkt_wydruku(wydruk: str, poczatek: str) -> str:
    """Jeden punkt listy wydruku (od „- “ do następnego punktu), który
    zaczyna się od `poczatek`. Kierunek błędu sprawdza się w tym punkcie,
    a nie w całym wydruku."""
    punkty = [p for p in wydruk.split("\n- ") if p.startswith(poczatek)]
    assert len(punkty) == 1, poczatek
    return punkty[0]


def test_wydruk_2027_nazywa_straty_ip_box_i_nie_zaklada_umowy_jako_zastrzezenia(
    conn: sqlite3.Connection,
):
    """Pozycje, których program nie liczy, mają być w wydruku z kierunkiem
    błędu. Zastrzeżenie o dochodzie ze skali z innych źródeł znika, bo PIT-11
    jest już w podstawie."""
    rok = 2027
    _rok_dzialalnosci(conn, rok, przychod="1200000.00")
    _umowa_pit11(conn, rok)

    wydruk = danina_solidarnosciowa.formatuj_wydruk(
        danina_solidarnosciowa.wylicz(conn, rok)
    )

    # Art. 30h ust. 3 mówi, które dokumenty liczą się do podstawy (warunek „podatek
    # należny” z PIT-11), a nie pomniejsza dochodu. Pomniejszenie składek jest w ust. 2 pkt 1,
    # więc ust. 3 nie może wisieć przy składkach z działalności.
    assert "art. 30h ust. 3" not in _punkt_wydruku(wydruk, "Składki społeczne z działalności")
    assert "art. 30h ust. 3 pkt 1" in _punkt_wydruku(wydruk, "Wpisy PIT-40A")
    assert "art. 30c ust. 2 pkt 2 lit. a" in wydruk
    assert "Dochodów ze skali z innych źródeł" not in wydruk
    assert "program nie zna" not in wydruk
    assert "pomniejszają podstawę daniny" in _punkt_wydruku(wydruk, "Straty z art. 9")
    assert "IP Box" in _punkt_wydruku(wydruk, "Dochód z kapitałów")
    assert "ZANIŻONA" in _punkt_wydruku(wydruk, "Dochód z kapitałów")
    assert "odmawia" in _punkt_wydruku(wydruk, "Składki społeczne z działalności")


def test_wydruk_liniowy_2026_mowi_o_odliczeniu_i_stratach_nierozstrzygnietych(
    conn: sqlite3.Connection,
):
    """Wydruk roku 2026 na liniowym: składka zdrowotna jest odliczana do
    limitu, a straty za 2026 nie pomniejszają podstawy daniny. Kwota tego nie pokaże,
    więc sprawdzają to zdania w treści."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, forma="liniowy", przychod="1200000.00")
    _umowa_pit11(conn, rok)

    wydruk = danina_solidarnosciowa.formatuj_wydruk(
        danina_solidarnosciowa.wylicz(conn, rok)
    )
    # Akapity są łamane wierszami, więc zdanie sprawdza się po ujednoliceniu spacji.
    zwykly = " ".join(wydruk.split())

    assert "Na liniowym odlicza się składkę zdrowotną" in zwykly
    assert "Składka zdrowotna na skali:" in zwykly
    assert "NIE pomniejszają podstawy daniny" in _punkt_wydruku(wydruk, "Straty z art. 9")


def test_zastrzezenia_sa_w_wydruku_takze_gdy_danina_sie_nie_nalezy(conn: sqlite3.Connection):
    """Zastrzeżenia (dochody spoza programu, straty, małżonek,
    PIT-40A) dotyczą też wyniku „nie należy się”, bo dochód spoza programu
    może przesunąć podstawę ponad próg. Wydruk ma je zawsze."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="50000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    assert dane.czy_nalezna is False
    assert "NIE JEST należna" in wydruk
    assert "## Zastrzeżenia" in wydruk
    assert "Dochód z kapitałów" in _punkt_wydruku(wydruk, "Dochód z kapitałów")
    assert "małżonkiem" in _punkt_wydruku(wydruk, "Wspólne rozliczenie")
    assert "PIT-40A" in _punkt_wydruku(wydruk, "Wpisy PIT-40A")


def test_wydruk_skali_wspolne_rozliczenie_wskazuje_art_6_a_nie_art_27(conn: sqlite3.Connection):
    """Wspólne rozliczenie (art. 6 ust. 2) i samotny rodzic (art. 6 ust. 4c–4d) to sposoby
    obliczenia podatku skalą. Art. 30h ust. 2 nie odsyła do art. 6, więc wydruk nie może
    przypisywać tej zmiany art. 27 ust. 9 i 9a: te dotyczą dochodów z zagranicy, które
    danina bierze do podstawy (art. 30h ust. 2 w zw. z art. 27 ust. 9 i 9a, poz. 592)."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="50000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    punkt = _punkt_wydruku(wydruk, "Wspólne rozliczenie")
    assert "art. 6 ust. 2" in punkt
    assert "art. 6 ust. 4c" in punkt
    assert "nie odsyła do art. 6" in punkt
    assert "art. 27 ust. 9" not in punkt
    assert "art. 27 ust. 9 i 9a" in _punkt_wydruku(wydruk, "Dochody z zagranicy")


def test_wydruk_liniowego_mowi_ze_wspolne_rozliczenie_nie_ma_zastosowania(conn: sqlite3.Connection):
    """Na liniowym art. 6 ust. 8 pkt 1 lit. a wyłącza wspólne rozliczenie i samotnego
    rodzica, gdy któryś z małżonków, rodzic albo dziecko stosuje art. 30c (poz. 592).
    Wydruk liniowego ma to powiedzieć wprost, bez odsyłania do skali."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, forma="liniowy", przychod="50000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    punkt = _punkt_wydruku(wydruk, "Wspólne rozliczenie")
    assert "art. 6 ust. 8 pkt 1 lit. a" in punkt
    assert "nie mają zastosowania" in punkt
    assert "nie odsyła do art. 6" not in punkt


def test_zastrzezenia_jedna_lista_dla_wydruku_i_ekranow(conn: sqlite3.Connection):
    """Okno i strona biorą zastrzeżenia z tej samej funkcji co wydruk: tekst
    nie może się rozjechać między nimi."""
    rok = 2026
    _rok_dzialalnosci(conn, rok, przychod="1300000.00")
    _umowa_pit11(conn, rok)

    dane = danina_solidarnosciowa.wylicz(conn, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    for punkt in danina_solidarnosciowa.zastrzezenia(dane):
        assert punkt in wydruk
    assert danina_solidarnosciowa.rozstrzygniecie(dane) == "Danina należna: 15600 zł."


# --- odmowa przy innym tytule ubezpieczenia --------------------------------


@pytest.fixture
def conn_bez_zbiegu(tmp_path):
    """Jak `conn`, ale okres ubezpieczenia podatnika ma kod inny niż zbieg
    tytułów 05 10 (tu 05 70)."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie, kod_tytulu="05 70 00")
    yield polaczenie
    polaczenie.close()


def test_bez_podstawy_pod_05_70_odmawia_i_nie_zeruje_skladek(
    conn_bez_zbiegu: sqlite3.Connection,
):
    """Kod 05 70 bez zapisanej podstawy preferencyjnej to odmowa (`skladki_spoleczne`), a nie zerowe
    składki: program nie przyjmuje najniższej kwoty za twierdzenie bez pokrycia. Test nie dowodzi,
    że składki z innego tytułu są zerem; zbieg 05 10 liczy `skladki_spoleczne` osobno."""
    rok = 2026
    _rok_dzialalnosci(conn_bez_zbiegu, rok, przychod="1200000.00")

    with pytest.raises(PodatkiError) as blad:
        danina_solidarnosciowa.wylicz(conn_bez_zbiegu, rok)

    assert blad.value.kod == "podatki.zakres_skladek_nieobslugiwany"


def _danina_do_wydruku(rok: int, skladki: str, strata: str) -> danina_solidarnosciowa.DaninaSolidarnosciowa:
    """Dane daniny z liczb podanych wprost: test sprawdza tabelę wydruku, nie silnik."""
    return danina_solidarnosciowa.DaninaSolidarnosciowa(
        rok=rok,
        forma="skala",
        podstawa_dzialalnosci=Decimal("1050000"),
        podstawa_pit11=Decimal("0"),
        podstawa_zrodlowa=Decimal("1050000"),
        prog=Decimal("1000000"),
        stawka=Decimal("0.04"),
        nadwyzka=Decimal("50000"),
        danina_nalezna=Decimal("2000"),
        skladki_spoleczne_odliczone=Decimal(skladki),
        strata_odliczona=Decimal(strata),
    )


def test_wydruk_pokazuje_zaplacone_skladki_a_nie_zero():
    """Składki zapłacone 12 000 zł są odliczone przed podstawą i mają własny wiersz. Wydruk
    nie mówi, że program przyjmuje składki jako zero (C071#3)."""
    wydruk = danina_solidarnosciowa.formatuj_wydruk(_danina_do_wydruku(2026, "12000", "0"))

    assert "| Składki społeczne z działalności odliczone w roku (art. 26 ust. 1 pkt 2 lit. a, zapłacone) | 12000.00 zł |" in wydruk
    assert "przyjmuje je jako zero" not in wydruk
    assert "Składki społeczne z działalności (art. 26 ust. 1 pkt 2 i 2a) są odliczone tylko w kwocie" in wydruk


def test_wydruk_2027_pokazuje_strate_odjeta_od_daniny():
    wydruk = danina_solidarnosciowa.formatuj_wydruk(_danina_do_wydruku(2027, "0", "5000"))

    assert "| Strata z lat ubiegłych odliczona od podstawy (art. 30h ust. 2 pkt 1 lit. a) | 5000.00 zł |" in wydruk


def test_wydruk_2026_nie_pokazuje_straty_bo_nie_pomniejsza_daniny():
    wydruk = danina_solidarnosciowa.formatuj_wydruk(_danina_do_wydruku(2026, "0", "5000"))

    assert "| Strata z lat" not in wydruk


@pytest.fixture
def conn_pelny_zus(tmp_path):
    """Pełny ZUS właściciela 05 10 00 (emerytalne, rentowe, chorobowe, wypadkowe, podstawa 5 652,00 zł)
    bez zbiegu tytułów, więc bez PIT-11. Fixture `conn` zakłada zbieg, dlatego osobna baza."""
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zus_wlasciciela(polaczenie, rok=2026)
    yield polaczenie
    polaczenie.close()


def test_pelny_zus_z_wplatami_odlicza_skladki_przed_podstawa(conn_pelny_zus: sqlite3.Connection):
    """Działalność 1 300 000 zł, pełny ZUS wpłacony za 12 miesięcy (C071#3).
    Ręcznie, z podstawy 5 652,00 zł za miesiąc:
    emerytalne 19,52 % = 1 103,27; rentowe 8 % = 452,16; chorobowe 2,45 % = 138,47;
    wypadkowe 1,67 % = 94,39; razem za miesiąc 1 788,29 zł.
    Odliczenie roku: 12 × 1 788,29 = 21 459,48 zł (wpłata każdego miesiąca w pełnej należnej).
    Podstawa skali: 1 300 000 − 21 459,48 = 1 278 540,52, zaokrąglone do 1 278 541 zł.
    Danina: (1 278 541 − 1 000 000) × 4 % = 11 141,64, zaokrąglone do 11 142 zł.
    Składek nie wolno przyjąć jako zera ani odliczyć drugi raz od dochodu daniny."""
    rok = 2026
    _rok_dzialalnosci(conn_pelny_zus, rok, przychod="1300000.00")

    dane = danina_solidarnosciowa.wylicz(conn_pelny_zus, rok)
    wydruk = danina_solidarnosciowa.formatuj_wydruk(dane)

    assert dane.forma == "skala"
    assert dane.skladki_spoleczne_odliczone == Decimal("21459.48")
    assert dane.podstawa_dzialalnosci == Decimal("1278541")
    assert dane.danina_nalezna == Decimal("11142")
    assert "| Składki społeczne z działalności odliczone w roku (art. 26 ust. 1 pkt 2 lit. a, zapłacone) | 21459.48 zł |" in wydruk
    assert "przyjmuje je jako zero" not in wydruk
