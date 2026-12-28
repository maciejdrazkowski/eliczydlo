"""Testy `podatki.pit36_roczny` — mirror `test_podatki_pit36l_roczny
.py`, ale dla skali: dochód roczny z korektą remanentową, podatek wg
progów skali (bez odliczenia składki zdrowotnej), odmowa dla roku o
formie niejednolitej i dla roku niekompletnego (miesiąc niezamknięty).
Oczekiwane kwoty policzone RĘCZNIE, nie testowaną funkcją."""

from __future__ import annotations

from eliczydlo.bledy import KpirError, PodatkiError
import dataclasses
import sqlite3
from datetime import date, timedelta
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie, zamkniecie_roku
from eliczydlo.podatki import (
    pit36_roczny,
    pit36l_roczny,
    pit36l_xml,
    pit37,
    profil as podatki_profil,
    stawki,
    ubezpieczenie,
    wplaty,
)
from tests.conftest import (
    PESEL_WLASCICIELA_TESTOWY,
    SKLADKA_SPOLECZNA_MIESIECZNA,
    zasiej_pit11_bez_wyplat,
    zasiej_zbieg_tytulow,
)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    zasiej_pit11_bez_wyplat(polaczenie, rok=2026)
    yield polaczenie
    polaczenie.close()


def _profil_skala(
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
    """Parametry jawne, nie `**nadpisz` + `dict.update` (wzorzec `_profil`
    w `test_podatki_skladka_roczna.py`) — tamten wzorzec nie przechodzi
    mypy (splat `dict[str, str | date | None]` w precyzyjnie otypowane
    kwargs `zapisz`), a to jest NOWY plik, więc nie ma powodu przenosić
    tu tego samego, już istniejącego długu."""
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


def _remanent_poczatkowy(
    conn: sqlite3.Connection, rok: int, *, wartosc: str = "0"
) -> None:
    """Musi być wołane PRZED pierwszym `_zaksieguj_przychod` — remanent
    początkowy jest wymaganą pozycją nr 1 księgi (`kpir_model.
    zaksieguj_przychod` odmawia bez niego)."""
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
    """Zamyka wszystkie miesiące roku (poza `pomin_miesiac`, jeśli podany)
    i zapisuje remanent końcowy — wołać PO zaksięgowaniu przychodów."""
    for m in range(1, 13):
        if m == pomin_miesiac:
            continue
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=rok, data_spisu=date(rok, 12, 31), wartosc=Decimal(remanent_koncowy)
    )


def test_dochod_i_podatek_skali_bez_korekty_remanentowej(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.przychod_roczny == Decimal("50000.00")
    assert dane.koszty_roczne == Decimal("0")
    assert dane.korekta_remanentowa == Decimal("0")
    assert dane.dochod_roczny == Decimal("50000.00")

    # Podstawa 50 000 zł, pod progiem 120 000 zł: 12% - kwota zmniejszająca
    # 3 600 zł = 6 000 - 3 600 = 2 400 zł. Żadnego odliczenia składki
    # zdrowotnej — na skali, od 2022 r., nie pomniejsza podstawy.
    assert dane.podstawa_opodatkowania == Decimal("50000")
    assert dane.podatek_nalezny_roczny == Decimal("2400")

    # Bez korekty remanentowej dochód roczny = dochód narastająco grudnia,
    # więc zaliczka należna za rok (ta sama funkcja skali) wychodzi na tę
    # samą kwotę co podatek należny roczny.
    assert dane.zaliczki_nalezne_rocznie == dane.podatek_nalezny_roczny
    assert dane.zaliczki_zaplacone_rocznie == Decimal("0")
    assert dane.kwota_do_doplaty == dane.podatek_nalezny_roczny


def test_korekta_remanentowa_dodatnia_podnosi_podatek(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok, remanent_koncowy="500")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.korekta_remanentowa == Decimal("500")
    assert dane.dochod_roczny == Decimal("50500.00")
    assert dane.podstawa_opodatkowania == Decimal("50500")
    # 50 500 × 12% - 3 600 = 6 060 - 3 600 = 2 460.
    assert dane.podatek_nalezny_roczny == Decimal("2460")


def test_korekta_remanentowa_ujemna_obniza_dochod(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok, wartosc="1000")
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok, remanent_koncowy="200")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.korekta_remanentowa == Decimal("-800")
    assert dane.dochod_roczny == Decimal("50000.00") - Decimal("800")


def test_podstawa_powyzej_progu_uzywa_drugiej_stawki(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "150000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("150000.00")
    # 120 000 × 12% - 3 600 + (150 000 - 120 000) × 32%
    # = 14 400 - 3 600 + 9 600 = 20 400.
    assert dane.podatek_nalezny_roczny == Decimal("20400")


def test_odmawia_bez_profilu_nie_zaklada_formy(conn: sqlite3.Connection):
    """Bez profilu w bazie PIT-36 nie zakłada formy: odmowa kodem
    `podatki.brak_profilu`, nie wynik policzony wg cudzej formy."""
    rok = 2026
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(PodatkiError) as blad:
        pit36_roczny.wylicz(conn, rok)
    assert blad.value.kod == "podatki.brak_profilu"


@pytest.mark.parametrize("forma", ["liniowy", "ryczalt"])
def test_odmawia_dla_roku_w_calosci_nieskalowego(conn: sqlite3.Connection, forma: str):
    """Jednolita forma inna niż skala przez cały rok, księga zamknięta: PIT-36 odmawia kodem
    `podatki.rok_o_formie_niejednolitej` i nie liczy podatku skalą."""
    rok = 2026
    _profil_skala(conn, forma_opodatkowania=forma)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(PodatkiError) as blad:
        pit36_roczny.wylicz(conn, rok)
    assert blad.value.kod == "podatki.rok_o_formie_niejednolitej"
    assert forma in str(blad.value)


def test_odmawia_dla_roku_o_formie_mieszanej(conn: sqlite3.Connection):
    # Stan mieszany wstawiony wprost do bazy: program nie zmienia formy w trakcie roku (art. 9a PIT).
    rok = 2026
    _profil_skala(conn, obowiazuje_od=date(rok, 1, 1), obowiazuje_do=date(rok, 6, 30))
    _profil_skala(conn, obowiazuje_od=date(rok, 7, 1), forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    with pytest.raises(PodatkiError) as wyjatek:
        pit36_roczny.wylicz(conn, rok)
    assert "liniowy" in str(wyjatek.value)
    assert "skala" in str(wyjatek.value)


def test_odmawia_dla_roku_z_niezamknietym_miesiacem(conn: sqlite3.Connection):
    """Miesiąc bez wpisów, ale też bez formalnego zamknięcia, nie jest
    miesiącem z zerowym dochodem — jest miesiącem, o którym program
    niczego nie wie. Rozliczenie roczne ma to powiedzieć wprost."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok, pomin_miesiac=6)

    with pytest.raises(KpirError, match="2026-06"):
        pit36_roczny.wylicz(conn, rok)


def test_wylicz_rok_bez_stawek_rzuca_blad_czytelny_przed_kompletnoscia(conn: sqlite3.Connection):
    with pytest.raises(PodatkiError, match="2028"):
        pit36_roczny.wylicz(conn, 2028)


def test_wylicz_bez_remanentu_koncowego_rzuca_niekompletny(conn: sqlite3.Connection):
    _profil_skala(conn)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0")
    )
    with pytest.raises(KpirError):
        pit36_roczny.wylicz(conn, 2026)


def test_formatuj_wydruk_zawiera_kluczowe_kwoty(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)
    wydruk = pit36_roczny.formatuj_wydruk(dane)
    assert "# Dane do PIT-36 + PIT/B" in wydruk
    assert str(dane.dochod_roczny) in wydruk
    assert str(dane.podatek_nalezny_roczny) in wydruk
    assert "składka zdrowotna" in wydruk.lower()


def _dane_do_wydruku(**zmiany: Decimal) -> pit36_roczny.DaneRoczneP36:
    """Kwoty wpisane z ręki. Rok 2026: przychód 50 000,00 zł, bez kosztów i remanentów, dochód 50 000,00 zł,
    podatek na skali 50 000 × 12% − 3 600 = 2 400 zł, bez zaliczek płatnika i bez zapłaconych zaliczek."""
    dane = pit36_roczny.DaneRoczneP36(
        rok=2026,
        przychod_roczny=Decimal("50000.00"),
        koszty_roczne=Decimal("0.00"),
        remanent_poczatkowy=Decimal("0.00"),
        remanent_koncowy=Decimal("0.00"),
        korekta_remanentowa=Decimal("0.00"),
        dochod_roczny=Decimal("50000.00"),
        odliczenie_skladek_spolecznych=Decimal("0.00"),
        dochod_dzialalnosci=Decimal("50000.00"),
        podstawa_przed_strata=Decimal("50000"),
        strata_odliczona=Decimal("0.00"),
        podstawa_opodatkowania=Decimal("50000"),
        podatek_nalezny_roczny=Decimal("2400"),
        zaliczki_nalezne_rocznie=Decimal("2400"),
        zaliczki_zaplacone_rocznie=Decimal("0.00"),
        skladka_zdrowotna_zaplacona_w_roku=Decimal("0.00"),
        podstawa_z_pracy=Decimal("0.00"),
        zaliczki_z_pracy=Decimal("0.00"),
        kwota_do_doplaty=Decimal("2400"),
    )
    return dataclasses.replace(dane, **zmiany)


def test_wydruk_doplaty_ma_kwoty_w_swoich_wierszach():
    wiersze = pit36_roczny.formatuj_wydruk(_dane_do_wydruku()).splitlines()

    assert "| Przychód roczny | 50000.00 zł |" in wiersze
    assert "| **Dochód roczny (po korekcie remanentowej)** | **50000.00 zł** |" in wiersze
    assert "| **Podatek należny roczny** | **2400 zł** |" in wiersze
    assert "| **DOPŁATA do urzędu** | **2400 zł** |" in wiersze
    assert "NADPŁATA" not in "\n".join(wiersze)


def test_wydruk_nadplaty_ma_kierunek_zwrotu():
    # Ręcznie: podatek 2 400 zł, zapłacone zaliczki 3 000 zł, do zapłaty 2 400 − 3 000 = −600 zł, czyli zwrot 600 zł.
    dane = _dane_do_wydruku(zaliczki_zaplacone_rocznie=Decimal("3000"), kwota_do_doplaty=Decimal("-600"))
    wydruk = pit36_roczny.formatuj_wydruk(dane)
    wiersze = wydruk.splitlines()

    assert "| Zaliczki ZAPŁACONE za okresy roku (ewidencja wpłat) | 3000 zł |" in wiersze
    assert "| **NADPŁATA (zwrot)** | **600 zł** |" in wiersze
    assert "DOPŁATA do urzędu" not in wydruk


def test_zaliczki_zaplacone_wchodza_do_rozliczenia_per_okres(conn: sqlite3.Connection):
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("300.00"),
    )

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.zaliczki_zaplacone_rocznie == Decimal("300.00")
    assert dane.kwota_do_doplaty == dane.podatek_nalezny_roczny - Decimal("300.00")


def _pit11_zamiast_zerowego(
    conn: sqlite3.Connection, rok: int, *, dochod: str, zaliczka: str
) -> None:
    """Zastępuje zerowy wpis z fixture (`zasiej_pit11_bez_wyplat`) jednym PIT-11
    z kwotami przykładu. Pozostałe wpisy roku są usuwane, więc składnik z pracy
    to dokładnie ten jeden dokument."""
    for informacja in pit37.informacje_roku(conn, rok):
        pit37.usun(conn, informacja.id)
    pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal(dochod),
        koszty_uzyskania=Decimal("0"),
        dochod=Decimal(dochod),
        zaliczka=Decimal(zaliczka),
        skladki_spoleczne=Decimal("0"),
        dzisiaj=date(2030, 1, 1),
    )


def test_skala_laczna_dzialalnosc_60000_i_praca_50000_z_zaliczka(conn: sqlite3.Connection):
    """Działalność 60 000 zł i umowa o pracę 50 000 zł (PIT-11, zaliczka płatnika
    2 400 zł).

    Ręcznie, krok po kroku (art. 27 ust. 1 i art. 63 § 1 Ordynacji):
      podstawa łączna: 60 000 + 50 000 = 110 000 zł (pod progiem 120 000 zł)
      podatek na skali: 110 000 × 12% = 13 200 zł
      kwota zmniejszająca, raz: 13 200 − 3 600 = 9 600 zł
      do dopłaty: 9 600 − 2 400 (zaliczka płatnika, raz) = 7 200 zł
    Liczenie osobno dla każdego źródła dałoby (60 000 × 12% − 3 600) + (50 000 × 12% − 3 600)
    = 3 600 + 2 400 = 6 000 zł i jest błędne: kwota zmniejszająca i próg są na całej podstawie."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "60000.00", 1)
    _zamknij_rok(conn, rok)
    _pit11_zamiast_zerowego(conn, rok, dochod="50000.00", zaliczka="2400.00")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.dochod_dzialalnosci == Decimal("60000.00")
    assert dane.podstawa_z_pracy == Decimal("50000.00")
    assert dane.podstawa_opodatkowania == Decimal("110000")
    assert dane.podatek_nalezny_roczny == Decimal("9600")
    assert dane.zaliczki_z_pracy == Decimal("2400.00")
    assert dane.kwota_do_doplaty == Decimal("7200")
    assert "Dochód ze stosunku pracy z PIT-11 po składkach (art. 27 ust. 1) | 50000.00 zł" in (
        pit36_roczny.formatuj_wydruk(dane)
    )


def test_skala_laczna_powyzej_progu_120000_stawka_32_procent_raz(conn: sqlite3.Connection):
    """Działalność 90 000 zł i umowa o pracę 50 000 zł: łącznie 140 000 zł, powyżej
    progu 120 000 zł. Podatek: 120 000 × 12% − 3 600 + (140 000 − 120 000) × 32%
    = 10 800 + 6 400 = 17 200 zł. Liczone osobno (90 000 zł daje 7 200 zł,
    50 000 zł daje 2 400 zł) wyszłoby 9 600 zł i próg 32% by nie zadziałał.
    Zaliczka płatnika 2 400 zł: 17 200 − 2 400 = 14 800 zł do dopłaty."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "90000.00", 1)
    _zamknij_rok(conn, rok)
    _pit11_zamiast_zerowego(conn, rok, dochod="50000.00", zaliczka="2400.00")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.podstawa_opodatkowania == Decimal("140000")
    assert dane.podatek_nalezny_roczny == Decimal("17200")
    assert dane.kwota_do_doplaty == Decimal("14800")


def _faktura_kosztowa(conn: sqlite3.Connection, miesiac: str, netto: str, nr: int) -> None:
    """Faktura zakupu zaksięgowana w koszty uzyskania (kol. 15) — wzorem
    `test_kpir_zamkniecie_roku._dodaj_wpis_zakupu`. NIP-y fikcyjne."""
    cur = conn.execute(
        """
        INSERT INTO faktura_zakupu (
            nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd
        ) VALUES (?, 'F/1', '1112223344', 'Dostawca', '9990001122', ?, ?, ?, ?, ?, 0.0, ?, 'PLN', 'x.xml', 'ok')
        """,
        (
            f"{nr:04d}TEST-{miesiac}",
            f"{miesiac}-15",
            f"{miesiac}-15",
            f"{miesiac}-15",
            f"{miesiac}-15",
            netto,
            netto,
        ),
    )
    conn.commit()
    faktura_id = db.wymagany_lastrowid(cur)
    kpir_model.zaksieguj_fakture_zakupu(conn, faktura_id, miesiac=miesiac, kolumna_kosztu="15")


def _wynagrodzenie_w_naturze_wpis(conn: sqlite3.Connection, rok: int, miesiac: str, kwota: str) -> int:
    """Wpis KPiR z wynagrodzeniem (kol. 14 i kol. 16) i wynagrodzeniem w naturze `kwota` w tym wpisie."""
    lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
    ).fetchone()[0]
    cur = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol9_wartosc_sprzedanych_towarow, "
        "kol10_pozostale_przychody, kol11_razem_przychod, kol12_zakup_towarow, kol13_koszty_uboczne_zakupu, "
        "kol14_wynagrodzenia, kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br, zrodlo_typ) "
        "VALUES (?, ?, ?, ?, ?, '0', '0', '0', '0', '0', ?, '0', ?, '0', 'dowod_wewnetrzny')",
        (rok, lp, miesiac, f"{miesiac}-10", "Wynagrodzenie", kwota, kwota),
    )
    conn.commit()
    wpis_id = db.wymagany_lastrowid(cur)
    kpir_model.ustaw_wynagrodzenie_natura(conn, wpis_id, Decimal(kwota))
    return wpis_id


def test_wynagrodzenie_w_naturze_zdejmuje_koszt_w_zeznaniu(conn: sqlite3.Connection):
    """Przychód 50 000 zł. Wynagrodzenie 4 826 zł w kol. 14 i kol. 16, z tego 4 826 zł w naturze
    (objaśnienie 22 pkt 2 lit. b DU/2025/1299). Koszty do dochodu: 0 + 0 + 4 826 − 4 826 = 0, więc dochód
    50 000 zł i podatek 12% × 50 000 − 3 600 = 2 400 zł. Przed poprawką koszty miesiąca liczyły naturę
    (4 826 zł), a roczne sumy nie, i asercja zgodności kosztów przerywała zeznanie."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _wynagrodzenie_w_naturze_wpis(conn, rok, f"{rok}-01", "4826.00")
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.koszty_roczne == Decimal("0")
    assert dane.dochod_roczny == Decimal("50000.00")
    assert dane.podatek_nalezny_roczny == Decimal("2400")


def test_strata_z_dzialalnosci_nie_kompensuje_dochodu_z_pracy(conn: sqlite3.Connection):
    """Działalność na stracie (−10 000 zł: faktura kosztowa, przychodu brak,
    rok kompletny remanentami zero) i umowa o pracę 50 000 zł (PIT-11, zaliczka
    i składki zero).

    Ręcznie: strata to nie dochód (art. 9 ust. 1a i 2 ustawy o PIT, Dz.U. 2026
    poz. 592, t.j.: „Jeżeli koszty uzyskania przekraczają sumę przychodów,
    różnica jest stratą ze źródła przychodów") i obniża tylko dochód z TEGO
    SAMEGO źródła w latach następnych (art. 9 ust. 3: „obniżyć dochód uzyskany
    z tego źródła w najbliższych kolejno po sobie następujących pięciu latach
    podatkowych"), więc `pit36_roczny` bierze `max(dochod_roczny, 0)` = 0
    i podstawa skali łącznej to 0 + 50 000 = 50 000 zł (art. 27 ust. 1 przez
    art. 9 ust. 1a: suma „dochodów z wszystkich źródeł przychodów"). Podatek
    50 000 × 12% − 3 600 = 2 400 zł; zaliczki zero, więc do dopłaty 2 400 zł
    (art. 45 ust. 4 pkt 1). Bez `max` podstawa byłaby 40 000 zł i podatek
    1 200 zł."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _faktura_kosztowa(conn, f"{rok}-01", "10000.00", 1)
    _zamknij_rok(conn, rok)
    _pit11_zamiast_zerowego(conn, rok, dochod="50000.00", zaliczka="0.00")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("-10000.00")
    assert dane.dochod_dzialalnosci == Decimal("0")
    assert dane.podstawa_opodatkowania == Decimal("50000")
    assert dane.podatek_nalezny_roczny == Decimal("2400")
    assert dane.kwota_do_doplaty == Decimal("2400")


def _pit11_z_kosztami_i_skladkami(
    conn: sqlite3.Connection,
    rok: int,
    *,
    przychod: str,
    koszty: str,
    skladki: str,
    zaliczka: str,
) -> None:
    """Jak `_pit11_zamiast_zerowego`, ale z kosztami i składkami społecznymi.
    Dochód z PIT-11 = przychód − koszty (art. 12 ust. 1 ustawy o PIT); składki
    są odejmowane od dochodu przy składaniu składnika (art. 27 ust. 1)."""
    for informacja in pit37.informacje_roku(conn, rok):
        pit37.usun(conn, informacja.id)
    pit37.zapisz(
        conn,
        rok=rok,
        rodzaj_informacji="PIT-11",
        platnik_nazwa="Pracodawca testowy",
        platnik_nip="5252248481",
        zrodlo=pit37.ZRODLO_STOSUNEK_PRACY,
        przychod=Decimal(przychod),
        koszty_uzyskania=Decimal(koszty),
        dochod=Decimal(przychod) - Decimal(koszty),
        zaliczka=Decimal(zaliczka),
        skladki_spoleczne=Decimal(skladki),
        dzisiaj=date(2030, 1, 1),
    )


def test_skladki_i_koszty_z_pit11_wchodza_do_podstawy_po_odjeciu(conn: sqlite3.Connection):
    """Działalność 60 000 zł; PIT-11 przychód 56 000, koszty 6 000 (dochód 50 000),
    składki społeczne 6 855, zaliczka płatnika 2 400.

    Ręcznie: składnik z pracy = 50 000 − 6 855 = 43 145; podstawa łączna
    = 60 000 + 43 145 = 103 145; podatek 103 145 × 12% = 12 377,40, minus 3 600
    = 8 777,40, do złotych 8 777 (art. 63 § 1 OP); do dopłaty 8 777 − 2 400 = 6 377.
    Test pilnuje, że do podstawy idzie dochód po kosztach MINUS składki, a nie
    przychód i nie dochód przed składkami."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "60000.00", 1)
    _zamknij_rok(conn, rok)
    _pit11_z_kosztami_i_skladkami(
        conn, rok, przychod="56000.00", koszty="6000.00", skladki="6855.00", zaliczka="2400.00"
    )

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.podstawa_z_pracy == Decimal("43145.00")
    assert dane.podstawa_opodatkowania == Decimal("103145")
    assert dane.podatek_nalezny_roczny == Decimal("8777")
    assert dane.kwota_do_doplaty == Decimal("6377")


def test_zaokraglenie_podstawy_raz_na_sumie_a_nie_osobno(conn: sqlite3.Connection):
    """Działalność 100 000,50 zł i umowa o pracę (dochód 50 000,50 zł, składki 0,
    zaliczka 0). Kwoty dobrane tak, żeby zaokrąglenie składników OSOBNO dało
    inną złotówkę podatku niż zaokrąglenie RAZ na sumie.

    Ręcznie: suma 150 001,00 zł, zaokrąglona RAZ do 150 001 zł (art. 63 § 1
    Ordynacji podatkowej, Dz.U. 2026 poz. 622, t.j.: „Podstawy opodatkowania,
    kwoty podatków (...) zaokrągla się do pełnych złotych w ten sposób, że
    końcówki kwot wynoszące mniej niż 50 groszy pomija się, a końcówki kwot
    wynoszące 50 i więcej groszy podwyższa się do pełnych złotych"). Osobne
    zaokrąglenie składników dałoby 100 001 + 50 001 = 150 002 zł — o złotówkę
    więcej.

    Podatek ponad progiem 120 000 zł (art. 27 ust. 1): 120 000 × 12% − 3 600
    + (podstawa − 120 000) × 32%. Na 150 001 zł: 10 800 + 30 001 × 32% =
    10 800 + 9 600,32 = 20 400,32, do złotych 20 400 zł. Na podstawie z osobnych
    zaokrągleń (150 002 zł): 10 800 + 9 600,64 = 20 400,64, czyli 20 401 zł —
    asercja podatku rozróżnia więc oba miejsca zaokrąglenia, nie tylko samą
    podstawę. Zaliczki zapłacone 0 i zaliczka z PIT-11 0, więc dopłata
    = podatek należny."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "100000.50", 1)
    _zamknij_rok(conn, rok)
    _pit11_zamiast_zerowego(conn, rok, dochod="50000.50", zaliczka="0.00")

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.podstawa_opodatkowania == Decimal("150001")
    assert dane.podatek_nalezny_roczny == Decimal("20400")
    assert dane.kwota_do_doplaty == Decimal("20400")


def test_odmawia_gdy_zbieg_a_brak_pit11_z_umowy(conn: sqlite3.Connection):
    """Zbieg tytułów 05 10 w roku bez PIT-11 z umowy o pracę: zeznanie na skali
    bez dochodu z pracy zaniża podstawę, więc program nie podaje kwoty."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "60000.00", 1)
    _zamknij_rok(conn, rok)
    for informacja in pit37.informacje_roku(conn, rok):
        pit37.usun(conn, informacja.id)

    with pytest.raises(PodatkiError) as wyjatek:
        pit36_roczny.wylicz(conn, rok)
    assert wyjatek.value.kod == "podatki.brak_pit11_umowa_o_prace"


def test_podstawa_opodatkowania_polowa_zlotego_z_parzystej_podstawy_rozroznia_tryb(
    conn: sqlite3.Connection,
):
    """`pit36_roczny.py` (docstring `wylicz`, sekcja "Zaokrąglenie do
    pełnych złotych PRZED zastosowaniem progów") deklaruje ROUND_HALF_UP
    art. 63 Ordynacji podatkowej dla `podstawa_opodatkowania` — jedyne
    miejsce w TYM pliku, gdzie `quantize` jest wołane wprost (podatek
    sam liczy `obliczenia.zaliczka_narastajaco_calkowita_skala`, inny
    moduł, osobno pokryty).

    Dochód roczny 50 000,50 zł dociera tu PRAWDZIWĄ arytmetyką (jeden
    wpis przychodu, zero kosztów, zero korekty remanentowej) — nie jako
    gotowy `Decimal` podany prosto do `quantize`. 50 000 jest PARZYSTE:
    ROUND_HALF_UP daje 50 001 zł, ROUND_HALF_EVEN dałoby 50 000 zł (bo
    50 000 jest parzyste) — dwa różne wyniki, więc mutacja trybu ma się
    tu na czym rozbić."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.50", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)

    assert dane.dochod_roczny == Decimal("50000.50")
    assert dane.podstawa_opodatkowania == Decimal("50001")



def test_wynagrodzenie_w_naturze_nie_wywraca_pit36l_liniowego(conn: sqlite3.Connection):
    """PIT-36L (liniowy) z wpisem w naturze (C063#2). Koszty roku i suma kosztów miesiąca odejmują naturę tak
    samo, więc `pit36l_roczny.wylicz` nie kończy się asercją „Rozjazd kosztów”. Przychód 50 000 zł, natura
    4 826 zł (kol. 14 i 16): koszty do dochodu 0 zł, dochód 50 000 zł, podatek liniowy 19 % × 50 000 = 9 500 zł.
    Przed poprawką koszty miesiąca liczyły naturę dwa razy, a roczne sumy nie, więc asercja padała."""
    rok = 2026
    _profil_skala(conn, forma_opodatkowania="liniowy")
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _wynagrodzenie_w_naturze_wpis(conn, rok, f"{rok}-01", "4826.00")
    _zamknij_rok(conn, rok)

    dane = pit36l_roczny.wylicz(conn, rok)

    assert dane.koszty_roczne == Decimal("0")
    assert dane.dochod_roczny == Decimal("50000.00")
    assert dane.podatek_nalezny_roczny == Decimal("9500")


def test_wydruk_mowi_ze_ulgi_i_malzonek_nie_sa_uwzglednione(conn: sqlite3.Connection):
    """Wydruk PIT-36 nie zna ulg ani małżonka, a odmowy generatora XML odsyłają właśnie do niego
    (C070#6). Ma to powiedzieć wprost, bo kwota bez ulgi jest zawyżona. Ręcznie: przychód 50 000 zł,
    podatek 12 % × 50 000 − 3 600 = 2 400 zł. Przed poprawką wydruk nie miał tego zdania."""
    rok = 2026
    _profil_skala(conn)
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zamknij_rok(conn, rok)

    dane = pit36_roczny.wylicz(conn, rok)
    wydruk = " ".join(pit36_roczny.formatuj_wydruk(dane).split())

    assert dane.podatek_nalezny_roczny == Decimal("2400")
    assert "Wydruk nie uwzględnia ulg (na dzieci, IKZE, darowizn, internetu) ani wspólnego rozliczenia z małżonkiem" in wydruk


@pytest.fixture
def conn_bez_zbiegu(tmp_path):
    """Baza bez zbiegu tytułów: jedyny właściciel ma okres 05 10 00 zakończony 30.06 (C070#5)."""
    polaczenie = db.polacz(tmp_path / "zamkniety_w_czerwcu.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _dzialalnosc_zakonczona_w_czerwcu(
    conn: sqlite3.Connection, rok: int, *, forma: str, wpis: date | None = None
) -> None:
    """Przychód 50 729,74 zł w stycznia, KPiR zamknięty do czerwca, składka społeczna 1 788,29 zł zapłacona za
    sześć miesięcy (jak w `zasiej_zus_wlasciciela`). Bez `wpis` koniec to 30.06 z remanentem na 30.06. Z `wpis`
    koniec to dzień przed wpisem przekształcenia, a remanent końcowy leży na dzień wpisu (spis zamykający JDG)."""
    koniec_okresu = date(rok, 6, 30) if wpis is None else wpis - timedelta(days=1)
    dzien_remanentu = koniec_okresu if wpis is None else wpis
    if wpis is not None:
        conn.execute("INSERT INTO przeksztalcenie (id, data_wpisu_krs) VALUES (1, ?)", (wpis.isoformat(),))
        conn.commit()
    _profil_skala(conn, forma_opodatkowania=forma)
    uid = ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Testowy", pesel=PESEL_WLASCICIELA_TESTOWY, rola="wlasciciel"
    )
    ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=koniec_okresu,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=("emerytalne", "rentowe", "chorobowe", "wypadkowe"),
        podstawa_deklarowana="5652.00",
    )
    for miesiac in range(1, 7):
        wplaty.zapisz(
            conn,
            rodzaj=wplaty.RODZAJ_SKLADKI_SPOLECZNE_WLASCICIELA,
            data_wplaty=date(rok, miesiac, 10),
            okres=f"{rok}-{miesiac:02d}",
            kwota=SKLADKA_SPOLECZNA_MIESIECZNA,
        )
    _remanent_poczatkowy(conn, rok)
    _zaksieguj_przychod(conn, f"{rok}-01", "50729.74", 1)
    for miesiac in range(1, 7):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{miesiac:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=rok,
        data_spisu=dzien_remanentu,
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({dzien_remanentu}),
        ze_spisu_zakonczenia=True,
    )


def test_skala_rok_zamkniety_w_czerwcu_nie_szuka_skladek_po_zamknieciu(conn_bez_zbiegu):
    """C070#5: przebieg i kontrola składek idą do miesiąca remanentu końcowego, a nie do grudnia.
    Ręcznie: 50 729,74 zł − 6 × 1 788,29 zł (10 729,74 zł) = 40 000 zł; 12 % × 40 000 − 3 600 = 1 200 zł.
    Przed poprawką `wylicz` pada na `podatki.brak_okresu_ubezpieczenia` dla lipca."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="skala")

    dane = pit36_roczny.wylicz(conn_bez_zbiegu, rok)

    assert dane.odliczenie_skladek_spolecznych == Decimal("10729.74")
    assert dane.podatek_nalezny_roczny == Decimal("1200")
    assert dane.kwota_do_doplaty == Decimal("1200")


def test_liniowy_rok_zamkniety_w_czerwcu_odlicza_tylko_szesc_skladek(conn_bez_zbiegu):
    """C070#5 dla PIT-36L: ten sam przebieg, odliczenie 6 × 1 788,29 zł = 10 729,74 zł, bez składki za lipiec."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="liniowy")

    dane = pit36l_roczny.wylicz(conn_bez_zbiegu, rok)

    assert dane.odliczenie_skladek_spolecznych == Decimal("10729.74")


@pytest.mark.parametrize(
    ("wpis", "odliczenie", "podatek"),
    [
        # Wpis 1.07 (koniec 30.06): sześć pełnych składek. Ręcznie: 50 729,74 zł − 6 × 1 788,29 zł = 40 000 zł;
        # 12 % × 40 000 − 3 600 = 1 200 zł.
        (date(2026, 7, 1), Decimal("10729.74"), Decimal("1200")),
        # Wpis 15.06 (koniec 14.06): czerwiec tylko do 14.06, składka w proporcji 14/30 (art. 18 ust. 9 i 10 u.s.u.s.).
        # Podstawa 5 652 zł × 14/30 = 2 637,60 zł; emerytalna 19,52 % = 514,86 zł, rentowa 8 % = 211,01 zł,
        # chorobowa 2,45 % = 64,62 zł, wypadkowa 1,67 % = 44,05 zł; razem czerwiec 834,54 zł.
        # Pełny miesiąc na 5 652 zł: 1 103,27 + 452,16 + 138,47 + 94,39 = 1 788,29 zł.
        # Odliczenie: 5 × 1 788,29 + 834,54 = 9 775,99 zł. Dochód 50 729,74 − 9 775,99 = 40 953,75 zł,
        # podstawa 40 954 zł; 12 % × 40 954 − 3 600 = 1 314,48 zł, podatek 1 314 zł.
        (date(2026, 6, 15), Decimal("9775.99"), Decimal("1314")),
    ],
)
def test_skala_wpis_przeksztalcenia_bez_configu_liczy_szesc_miesiecy(conn_bez_zbiegu, wpis, odliczenie, podatek):
    """Wpis przekształcenia bez daty w configu wyznacza koniec działalności (dzień przed wpisem). Składka za
    miesiąc końca liczy się do tego dnia, nie za cały miesiąc, a remanent na dzień wpisu zamyka działalność."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="skala", wpis=wpis)

    dane = pit36_roczny.wylicz(conn_bez_zbiegu, rok)

    assert dane.odliczenie_skladek_spolecznych == odliczenie
    assert dane.podatek_nalezny_roczny == podatek
    assert dane.kwota_do_doplaty == podatek


def test_wpis_bez_configu_i_ta_sama_data_w_configu_daja_ten_sam_wynik(conn_bez_zbiegu):
    """Koniec z wpisu i ta sama data w configu to jeden koniec: wynik PIT-36 nie zależy od miejsca zapisu daty."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="skala", wpis=date(2026, 6, 15))

    bez_configu = pit36_roczny.wylicz(conn_bez_zbiegu, rok)
    z_configu = pit36_roczny.wylicz(conn_bez_zbiegu, rok, data_zakonczenia=date(2026, 6, 14))

    assert z_configu == bez_configu


def test_liniowy_wpis_przeksztalcenia_1_07_odlicza_tylko_szesc_skladek(conn_bez_zbiegu):
    """Wpis 1.07.2026 dla PIT-36L: odliczenie 6 × 1 788,29 zł = 10 729,74 zł, bez składki za lipiec (tak jak przy
    remanencie na 30.06). Przed poprawką `wylicz` padał na lipcu bez okresu ubezpieczenia."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="liniowy", wpis=date(2026, 7, 1))

    dane = pit36l_roczny.wylicz(conn_bez_zbiegu, rok)

    assert dane.odliczenie_skladek_spolecznych == Decimal("10729.74")


def test_liniowy_wpis_przeksztalcenia_15_06_odlicza_skladke_za_czerwiec_w_proporcji(conn_bez_zbiegu):
    """Wpis 15.06 dla PIT-36L (koniec 14.06, config pusty): składka za czerwiec w proporcji 14/30, jak na skali.
    Ręcznie: 5 × 1 788,29 zł + 834,54 zł = 9 775,99 zł odliczenia; dochód 50 729,74 − 9 775,99 = 40 953,75 zł,
    podstawa 40 954 zł; 19 % × 40 954 = 7 781,26 zł, podatek 7 781 zł. Zaliczki XML mają ten sam koniec co wydruk."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="liniowy", wpis=date(2026, 6, 15))

    dane = pit36l_roczny.wylicz(conn_bez_zbiegu, rok)

    assert dane.odliczenie_skladek_spolecznych == Decimal("9775.99")
    assert dane.podatek_nalezny_roczny == Decimal("7781")
    assert dane.kwota_do_doplaty == Decimal("7781")
    assert pit36l_roczny.wylicz(conn_bez_zbiegu, rok, data_zakonczenia=date(2026, 6, 14)) == dane
    assert pit36l_xml.zaliczki_miesieczne(conn_bez_zbiegu, rok) == pit36l_xml.zaliczki_miesieczne(
        conn_bez_zbiegu, rok, data_zakonczenia=date(2026, 6, 14)
    )


def test_zdrowotna_za_czerwiec_zaplacona_w_lipcu_wchodzi_do_skladek_zaplaconych_w_roku(conn_bez_zbiegu):
    """Uwaga 2 (recenzja W44), PIT-36: koniec działalności 30.06, zdrowotna za czerwiec 1 000 zł zapłacona 20.07.2026.
    Składka zapłacona w roku (art. 30c ust. 2 ustawy o PIT, a w XML `skladki_do_zwrotu`) to 1 000 zł, nie 0 zł:
    wpłata nie zależy od tego, czy przebieg kończy się w czerwcu."""
    rok = 2026
    _dzialalnosc_zakonczona_w_czerwcu(conn_bez_zbiegu, rok, forma="skala")
    wplaty.zapisz(
        conn_bez_zbiegu,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 7, 20),
        okres="2026-06",
        kwota=Decimal("1000"),
    )

    dane = pit36_roczny.wylicz(conn_bez_zbiegu, rok)

    assert dane.skladka_zdrowotna_zaplacona_w_roku == Decimal("1000")


def test_kwartalne_skala_zaliczka_za_niepelny_kwartal_i_wplata_w_lipcu_wchodzi_do_rozliczenia(conn):
    """PIT-36 na skali, zaliczki kwartalne, koniec działalności 31.05.
    Przychód 50 000 zł w stycznia i 20 000 zł w kwietniu. Zaliczka za I kwartał: 12 % × 50 000 − 3 600 = 2 400 zł
    (okres 2026-03, wpłacona 20.04). Narastająco do 31.05: 12 % × 70 000 − 3 600 = 4 800 zł, więc zaliczka za niepełny II
    kwartał = 2 400 zł (okres 2026-06, wpłacona 20.07). Należne 4 800 zł, zapłacone 4 800 zł, do dopłaty 0 zł.
    Baza `conn` ma zbieg tytułów (okres 05 10 00 otwarty od 2020, który pokrywa miesiące roku) i zerowy PIT-11:
    zbieg wymaga składnika skali (`pit37.skladnik_skali`), a bez okresu ubezpieczenia `odliczenie_miesiaca` odmawia."""
    rok = 2026
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=False,
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    _zaksieguj_przychod(conn, f"{rok}-04", "20000.00", 2)
    for m in range(1, 6):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=rok,
        data_spisu=date(rok, 5, 31),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(rok, 5, 31)}),
        ze_spisu_zakonczenia=True,
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("2400"),
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 7, 20),
        okres="2026-06",
        kwota=Decimal("2400"),
    )

    dane = pit36_roczny.wylicz(conn, rok, od_dzialalnosci=date(rok, 1, 1))

    assert dane.zaliczki_nalezne_rocznie == Decimal("4800")
    assert dane.zaliczki_zaplacone_rocznie == Decimal("4800")
    assert dane.podatek_nalezny_roczny == Decimal("4800")
    assert dane.kwota_do_doplaty == Decimal("0")

def test_kwartalna_skala_zaliczka_za_marzec_po_koncu_lutego_wchodzi_do_naleznych(conn):
    """PIT-36 na skali, zaliczki kwartalne, koniec działalności 28.02.2026, więc marzec jest miesiącem 3 kwartału po
    końcu (art. 44 ust. 3g i 3h ustawy o PIT). Przychód stycznia 50 000 zł, bez kosztów. Podatek roczny na skali:
    12 % × 50 000 zł − 3 600 zł = 2 400 zł. Zaliczka za I kwartał (marzec) 2 400 zł, wpłacona 20.04 (okres 2026-03).
    Oczekiwane: należne 2 400 zł, zapłacone 2 400 zł, dopłata 0 zł. Przed poprawką zaliczka za marzec leży poza
    przebiegiem do końca, więc należne wychodzą 0 zł i asercja należnych pada."""
    rok = 2026
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(rok, 1, 1),
        obowiazuje_do=None,
        forma_opodatkowania="skala",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1435",
        nazwa_urzedu="Urząd Skarbowy Warszawa-Śródmieście",
        adres_urzedu="ul. Marszałkowska 100/102",
        zaliczki_sposob="kwartalne",
        wczesniejsza_dzialalnosc=False,
    )
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=rok, data_spisu=date(rok, 1, 1), wartosc=Decimal("0"))
    _zaksieguj_przychod(conn, f"{rok}-01", "50000.00", 1)
    for m in range(1, 3):
        zamkniecie.zamknij_miesiac(conn, f"{rok}-{m:02d}")
    zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        rok=rok,
        data_spisu=date(rok, 2, 28),
        wartosc=Decimal("0"),
        pozycje=[],
        dni_spisu_zakonczenia=frozenset({date(rok, 2, 28)}),
        ze_spisu_zakonczenia=True,
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("2400"),
    )

    dane = pit36_roczny.wylicz(conn, rok, od_dzialalnosci=date(rok, 1, 1), data_zakonczenia=date(rok, 2, 28))

    assert dane.zaliczki_zaplacone_rocznie == Decimal("2400")
    assert dane.zaliczki_nalezne_rocznie == Decimal("2400")
    assert dane.kwota_do_doplaty == Decimal("0")

