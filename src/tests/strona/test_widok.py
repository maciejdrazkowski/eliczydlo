"""Konstruktory typów widoku: odmowy budowy, które nie mogą przejść do strony."""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.strona.widok import (
    Czynnosc,
    Komorka,
    Komunikat,
    Kolumna,
    Odbiorca,
    Pole,
    PasekDzialan,
    Potwierdzenie,
    Pusto,
    RodzajCzynnosci,
    RodzajPola,
    Sekcja,
    StanWysylki,
    Tabela,
    TabelaPol,
    Ton,
    Warianty,
    WariantWidoku,
    Wiersz,
    WierszPol,
    WynikWysylki,
    Zestawienie,
    Zgoda,
    ZgodyTabeli,
)

PUSTO = Pusto(zdanie="Brak danych.")
ODSYLACZ = Czynnosc(etykieta="Wróć", adres="/wroc")


def _kolumny(ile: int) -> tuple[Kolumna, ...]:
    return tuple(Kolumna(klucz=f"k{i}", naglowek=f"Kolumna {i}") for i in range(ile))


def _pole(
    klucz: str,
    rodzaj: RodzajPola = RodzajPola.TEKST,
    opcjonalne: bool = False,
    blad: str = "",
    klucz_wyboru: str = "",
) -> Pole:
    return Pole(
        klucz=klucz,
        etykieta=klucz,
        rodzaj=rodzaj,
        opcjonalne=opcjonalne,
        blad=blad,
        klucz_wyboru=klucz_wyboru,
    )


def test_tabela_z_siedmioma_kolumnami_daje_value_error() -> None:
    with pytest.raises(ValueError, match="7 kolumn"):
        Tabela(id="t", podpis="Tabela", kolumny=_kolumny(7), wiersze=(), pusto=PUSTO)


def test_zestawienie_z_siedemnastoma_kolumnami_przechodzi() -> None:
    zestawienie = Zestawienie(id="z", podpis="Zestawienie", kolumny=_kolumny(17), wiersze=(), pusto=PUSTO)
    assert len(zestawienie.kolumny) == 17


def test_wiersz_z_inna_liczba_komorek_daje_value_error() -> None:
    wiersz = Wiersz(id="w1", adres="/w1", komorki=(Komorka(tekst="a"),))
    with pytest.raises(ValueError, match="w1"):
        Tabela(id="t", podpis="Tabela", kolumny=_kolumny(2), wiersze=(wiersz,), pusto=PUSTO)


def test_suma_z_inna_liczba_komorek_daje_value_error() -> None:
    with pytest.raises(ValueError, match="Suma"):
        Zestawienie(id="z", podpis="Z", kolumny=_kolumny(2), wiersze=(), pusto=PUSTO, suma=(Komorka(tekst="a"),))


def test_zgoda_wiersza_bez_zgod_tabeli_daje_value_error() -> None:
    wiersz = Wiersz(id="w1", adres="/w1", komorki=(Komorka(tekst="a"),), zgoda=Zgoda.PUSTA)
    with pytest.raises(ValueError, match="nie ma zgód"):
        Tabela(id="t", podpis="Tabela", kolumny=_kolumny(1), wiersze=(wiersz,), pusto=PUSTO)


def test_zgoda_z_nazwa_zgoda_bez_kodu_wiersza_daje_value_error() -> None:
    wiersz = Wiersz(id="w1", adres="/w1", komorki=(Komorka(tekst="a"),), zgoda=Zgoda.PUSTA)
    zgody = ZgodyTabeli(id="zg", przyjmij=ODSYLACZ)
    with pytest.raises(ValueError, match="wymaga kodu"):
        Tabela(id="t", podpis="Tabela", kolumny=_kolumny(1), wiersze=(wiersz,), pusto=PUSTO, zgody=zgody)


def test_zgoda_wiersza_w_zestawieniu_daje_value_error() -> None:
    wiersz = Wiersz(id="w1", adres="/w1", komorki=(Komorka(tekst="a"),), zgoda=Zgoda.ZAZNACZONA)
    with pytest.raises(ValueError, match="nie ma zgód"):
        Zestawienie(id="z", podpis="Z", kolumny=_kolumny(1), wiersze=(wiersz,), pusto=PUSTO)


def test_zapis_bez_id_polecenia_i_formularza_daje_value_error() -> None:
    with pytest.raises(ValueError, match="id_polecenia"):
        Czynnosc(etykieta="Zapisz", adres="/zapisz", rodzaj=RodzajCzynnosci.ZAPIS)


def test_zapis_zablokowany_powodem_przechodzi_bez_id_i_formularza() -> None:
    zapis = Czynnosc(etykieta="Zapisz", adres="/zapisz", rodzaj=RodzajCzynnosci.ZAPIS, powod="Brak zgody.")
    assert zapis.powod == "Brak zgody."


def test_id_polecenia_poza_zapisem_daje_value_error() -> None:
    with pytest.raises(ValueError, match="nie jest zapisem"):
        Czynnosc(etykieta="Otwórz", adres="/otworz", rodzaj=RodzajCzynnosci.ODCZYT, id_polecenia="abc")


def test_blad_bez_co_dalej_daje_value_error() -> None:
    with pytest.raises(ValueError, match="co dalej"):
        Komunikat(ton=Ton.BLAD, co_sie_stalo="Nie policzono.")


def test_zwinieta_sekcja_z_bledem_daje_value_error() -> None:
    pole = _pole("nip", opcjonalne=True, blad="Zły NIP.")
    with pytest.raises(ValueError, match="z błędem"):
        Sekcja(tytul="Rzadsze", pola=(pole,), zwinieta=True)


def test_zwinieta_sekcja_z_pustym_polem_wymaganym_daje_value_error() -> None:
    with pytest.raises(ValueError, match="puste pole wymagane"):
        Sekcja(tytul="Dane", pola=(_pole("nazwa"),), zwinieta=True)


def test_otwarta_sekcja_z_pustym_polem_wymaganym_przechodzi() -> None:
    assert Sekcja(tytul="Dane", pola=(_pole("nazwa"),)).zwinieta is False


def test_podpowiedz_bez_klucza_wyboru_daje_value_error() -> None:
    with pytest.raises(ValueError, match="klucz_wyboru"):
        _pole("uwaga", RodzajPola.PODPOWIEDZ)


def test_tabela_pol_bez_wierszy_daje_value_error() -> None:
    with pytest.raises(ValueError, match="nie ma wierszy"):
        TabelaPol(klucz="pozycje", tytul="Pozycje", wiersze=(), dodaj="dodaj:pozycje")


def test_tabela_pol_z_kluczem_bez_numeru_wiersza_daje_value_error() -> None:
    wiersz = WierszPol(pola=(_pole("pozycje.cena"),))
    with pytest.raises(ValueError, match="pozycje.0"):
        TabelaPol(klucz="pozycje", tytul="Pozycje", wiersze=(wiersz,), dodaj="dodaj:pozycje")


def test_tabela_pol_z_roznym_ukladem_daje_value_error() -> None:
    pierwszy = WierszPol(pola=(_pole("pozycje.0.cena"),))
    drugi = WierszPol(pola=(_pole("pozycje.1.cena"), _pole("pozycje.1.ilosc")))
    with pytest.raises(ValueError, match="inny układ"):
        TabelaPol(klucz="pozycje", tytul="Pozycje", wiersze=(pierwszy, drugi), dodaj="dodaj:pozycje")


def test_pasek_bez_czynnosci_glownej_zdania_i_powodu_daje_value_error() -> None:
    with pytest.raises(ValueError, match="czynności głównej"):
        PasekDzialan(glowna=None)


def test_potwierdzenie_bez_skutkow_daje_value_error() -> None:
    with pytest.raises(ValueError, match="skutkach"):
        Potwierdzenie(pytanie="Wysłać?", czesci=(), skutki=(), wykonaj=ODSYLACZ, wroc=ODSYLACZ)


def test_potwierdzenie_z_polami_bez_skrotu_daje_value_error() -> None:
    wykonaj = Czynnosc(
        etykieta="Wyślij",
        adres="/wyslij",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="p",
        formularz="f",
        pola=(("klucz", "wartosc"),),
    )
    with pytest.raises(ValueError, match="skrótu"):
        Potwierdzenie(pytanie="Wysłać?", czesci=(), skutki=("Skutek.",), wykonaj=wykonaj, wroc=ODSYLACZ)


def test_potwierdzenie_z_klawiszem_bez_sumy_kontrolnej_daje_value_error() -> None:
    # Klawisz skrótu nie zastępuje sumy kontrolnej, którą potwierdzenie sprawdza w polu wykonania
    wykonaj = Czynnosc(
        etykieta="Wyślij",
        adres="/wyslij",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="p",
        formularz="f",
        pola=(("dane", "{}"),),
        skrot="N",
    )
    with pytest.raises(ValueError, match="skrótu"):
        Potwierdzenie(pytanie="Wysłać?", czesci=(), skutki=("Skutek.",), wykonaj=wykonaj, wroc=ODSYLACZ)


def test_potwierdzenie_z_suma_kontrolna_w_polu_przechodzi_bez_klawisza() -> None:
    wykonaj = Czynnosc(
        etykieta="Wyślij",
        adres="/wyslij",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia="p",
        formularz="f",
        pola=(("dane", "{}"), ("skrot_podgladu", "a1b2")),
    )
    potwierdzenie = Potwierdzenie(pytanie="Wysłać?", czesci=(), skutki=("Skutek.",), wykonaj=wykonaj, wroc=ODSYLACZ)
    assert potwierdzenie.wykonaj.skrot == ""


def test_warianty_z_jednym_wariantem_daje_value_error() -> None:
    wariant = WariantWidoku(kod="a", nazwa="A", skutki=())
    with pytest.raises(ValueError, match="co najmniej dwóch"):
        Warianty(id="w", pytanie="Który?", warianty=(wariant,), zapis=ODSYLACZ, stan_prawny=date(2026, 12, 31))


def test_wynik_w_toku_bez_odswiez_daje_value_error() -> None:
    with pytest.raises(ValueError, match="odświeżenia"):
        WynikWysylki(stan=StanWysylki.W_TOKU, odbiorca=Odbiorca.KSEF, co="KSeF")


def test_wynik_nieznany_bez_sprawdzenia_daje_value_error() -> None:
    with pytest.raises(ValueError, match="sprawdzenia"):
        WynikWysylki(stan=StanWysylki.NIEZNANE, odbiorca=Odbiorca.KSEF, co="KSeF")


def test_wynik_nieznany_z_poprawa_daje_value_error() -> None:
    with pytest.raises(ValueError, match="poprawy"):
        WynikWysylki(stan=StanWysylki.NIEZNANE, odbiorca=Odbiorca.KSEF, co="KSeF", sprawdz=ODSYLACZ, popraw=ODSYLACZ)


def test_wynik_odrzucony_bez_powodu_daje_value_error() -> None:
    with pytest.raises(ValueError, match="powodu"):
        WynikWysylki(stan=StanWysylki.ODRZUCONE, odbiorca=Odbiorca.ZUS, co="ZUS")
