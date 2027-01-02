"""Operacje zgłoszeń ulg firmy: zgłoszenie ulgi na prototyp i cofnięcie zgłoszenia."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.pit import usluga_ulgi, usluga_ulgi_firmy, usluga_ulgi_historia
from eliczydlo.moduly.pit.dane_ulgi import Ulga
from eliczydlo.moduly.pit.dane_ulgi_firmy import (
    CelAsi,
    CelSponsoringu,
    CofnijHistorie,
    CofnijZgloszenie,
    ListaZgloszen,
    PokazZgloszenia,
    RodzajUlgi,
    RodzajZabytku,
    RodzajZgloszenia,
    RozliczenieVat,
    TytulTerminala,
    WczesniejszeUlgi,
    Wielkosc,
    WpiszHistorie,
    ZapisanaHistoria,
    ZapisaneZgloszenie,
    ZgloszenieAsi,
    ZgloszenieDoliczeniaTermo,
    ZgloszenieDoliczeniaZabytki,
    ZgloszenieEkspansja,
    ZgloszeniePrototyp,
    ZgloszenieRobotyzacja,
    ZgloszenieSponsoring,
    ZgloszenieTerminal,
    ZgloszenieTermo,
    ZgloszenieWot,
    ZgloszenieWzrostu,
    ZgloszenieZabytki,
    ZgloszenieZbyciaAsi,
    ZgloszenieZbyciaRobota,
)
from eliczydlo.operacje.deklaracja import (
    CofaOperacja,
    CzynnoscWiersza,
    KolumnaWyniku,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    WynikLista,
)
from eliczydlo.silnik.kontekst import Kontekst

_COFNIECIE_ZGLOSZENIA = "Zgłoszenie cofniesz i wpiszesz od nowa."
_COFNIECIE_WPISU = "Wpisz zgłoszenie jeszcze raz."
_NAZWY_WCZESNIEJSZE = (
    (WczesniejszeUlgi.NIE_BYLO, "Nie było"),
    (WczesniejszeUlgi.WPISANE, "Była i jest już wpisana"),
)
_NAZWY_RODZAJU_ZABYTKU = (
    (RodzajZabytku.FUNDUSZ_REMONTOWY, "Fundusz remontowy wspólnoty albo spółdzielni"),
    (RodzajZabytku.PRACE, "Prace konserwatorskie albo roboty przy zabytku"),
)
_NAZWY_CELU_ASI = (
    (CelAsi.SPOLKA_ASI, "Alternatywna spółka inwestycyjna"),
    (CelAsi.SPOLKA_KAPITALOWA, "Spółka, w której ASI ma udziały"),
)
_NAZWY_TYTULU_TERMINALA = (
    (TytulTerminala.ROZPOCZECIE, "Rozpoczęcie przyjmowania płatności kartą"),
    (TytulTerminala.PO_PROGRAMIE, "Koniec programu, który zwracał wydatki"),
    (TytulTerminala.ZWROT_VAT, "Zwrot VAT jako mały podatnik"),
)
_NAZWY_CELU_SPONSORINGU = (
    (CelSponsoringu.SPORT, "Sport"),
    (CelSponsoringu.KULTURA, "Kultura"),
    (CelSponsoringu.NAUKA, "Nauka"),
)
_NAZWY_ROZLICZENIA_VAT = (
    (RozliczenieVat.MIESIECZNE, "Miesięcznie"),
    (RozliczenieVat.KWARTALNE, "Kwartalnie"),
)
_NAZWY_WIELKOSCI = (
    (Wielkosc.MIKRO_LUB_MALY, "Mikroprzedsiębiorca albo mały przedsiębiorca"),
    (Wielkosc.CO_NAJMNIEJ_5_ETATOW, "Inny podatnik, który przez cały rok zatrudnia co najmniej 5 pracowników na pełne etaty"),
    (Wielkosc.INNA, "Inny podatnik, bez podwyższenia kwoty"),
)


def _wybory_wspolnikow(k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    # Jedna pozycja na osobę, z ostatnim oknem. Wspólnik zmienia id przy każdej zmianie udziału, a osoba zostaje ta sama.
    ostatnie: dict[str, str] = {}
    for wspolnik in sorted(k.firma.wspolnicy, key=lambda w: w.okno.od):
        ostatnie[wspolnik.nazwa] = wspolnik.id
    return tuple((wspolnik_id, nazwa) for nazwa, wspolnik_id in ostatnie.items())


def _zdanie(z: ZapisaneZgloszenie) -> str:
    return z.zdanie


_NAZWY_RODZAJU_ULGI = (
    (RodzajUlgi.PROTOTYP, "Prototyp"),
    (RodzajUlgi.ZWIEKSZENIE_PRZYCHODOW, "Zwiększenie przychodów"),
    (RodzajUlgi.TERMOMODERNIZACJA, "Termomodernizacja"),
    (RodzajUlgi.SPORT_KULTURA_NAUKA, "Sponsoring"),
    (RodzajUlgi.ZABYTKI, "Zabytki"),
    (RodzajUlgi.ASI, "ASI"),
    (RodzajUlgi.TERMINAL, "Terminal płatniczy"),
    (RodzajUlgi.WOT, "Żołnierze WOT"),
    (RodzajUlgi.ROBOTYZACJA, "Robotyzacja"),
)
_NAZWY_RODZAJU_ZGLOSZENIA = (
    (RodzajZgloszenia.ULGA, "Ulga"),
    (RodzajZgloszenia.DOLICZENIE, "Doliczenie"),
)

# Listę zgłoszeń pokazuje ekran `/ulgi`, który ma menu PIT i dokłada odsyłacze do formularzy ulg.
OPERACJA_LISTY_ZGLOSZEN = Operacja(
    klucz="pit.ulga_zgloszenia",
    nazwa="Zgłoszone ulgi",
    opis="Ulgi i doliczenia zgłoszone za rok. Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania",
    skutek=Skutek.ODCZYT,
    polecenie=PokazZgloszenia,
    wykonaj=usluga_ulgi_firmy.pokaz_zgloszenia,
    dzien=lambda p: date(p.rok, 12, 31),
    dostepnosc=usluga_ulgi.dostepnosc_ulg,
    pola=(
        PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
    ),
    wynik=WynikLista(
        kolumny=(
            KolumnaWyniku(nazwa="rok", naglowek="Rok"),
            KolumnaWyniku(nazwa="ulga", naglowek="Ulga", nazwy=_NAZWY_RODZAJU_ULGI),
            KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU_ZGLOSZENIA),
            KolumnaWyniku(nazwa="wspolnik", naglowek="Wspólnik", brak="właściciel firmy"),
            KolumnaWyniku(nazwa="dzien_wpisu", naglowek="Dzień wpisu"),
        ),
        pusto="Nie ma zgłoszonych ulg.",
        czynnosci=(
            CzynnoscWiersza(operacja="pit.ulga_zgloszenie_cofnij", z_wiersza=(("id", "id"),), blokada=lambda _w: ""),
        ),
    ),
)
OPERACJE_LISTY_ZGLOSZEN: tuple[Operacja[PokazZgloszenia, ListaZgloszen, Never, Never], ...] = (OPERACJA_LISTY_ZGLOSZEN,)

type OperacjaZgloszenia = (
    Operacja[ZgloszeniePrototyp, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieTermo, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieDoliczeniaTermo, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieZabytki, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieDoliczeniaZabytki, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieAsi, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieZbyciaAsi, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieTerminal, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieWot, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieRobotyzacja, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieEkspansja, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieWzrostu, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieSponsoring, ZapisaneZgloszenie, Never, Never]
    | Operacja[ZgloszenieZbyciaRobota, ZapisaneZgloszenie, Never, Never]
    | Operacja[CofnijZgloszenie, ZapisaneZgloszenie, Never, Never]
)

OPERACJE_ZGLOSZEN_ULG: tuple[OperacjaZgloszenia, ...] = (
    Operacja(
        klucz="pit.ulga_prototyp_zglos",
        nazwa="Zgłoś ulgę na prototyp",
        opis=(
            "Koszty produkcji próbnej i wprowadzenia na rynek nowego produktu z prac badawczo-rozwojowych. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszeniePrototyp,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="koszty_produkcji", etykieta="Koszty produkcji próbnej", podpowiedz="Nowe środki trwałe z grup 3–6 i 8, ich ulepszenie i materiały, bez odliczonego VAT."),
            PoleWejscia(nazwa="koszty_wprowadzenia", etykieta="Koszty wprowadzenia na rynek", podpowiedz="Badania, certyfikaty, zezwolenia, bez odliczonego VAT."),
            PoleWejscia(nazwa="zwrocone_lub_odliczone", etykieta="Zwrócone albo już odliczone", podpowiedz="Ta część nie wchodzi do ulgi."),
            PoleWejscia(nazwa="w_dochodzie_zwolnionym", etykieta="Ujęte w dochodzie zwolnionym", podpowiedz="Koszty działalności w strefie albo z decyzją o wsparciu."),
            PoleWejscia(nazwa="produkt_z_prac_br", etykieta="Produkt powstał z prac badawczo-rozwojowych"),
            PoleWejscia(
                nazwa="udzial_licznik",
                etykieta="Udział: licznik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_mianownik",
                etykieta="Udział: mianownik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_termo_zglos",
        nazwa="Zgłoś termomodernizację",
        opis=(
            "Wydatki na przedsięwzięcie termomodernizacyjne w budynku, którego jesteś właścicielem. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieTermo,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="wczesniejsze",
                etykieta="Ulga odliczana przed używaniem programu",
                nazwy=_NAZWY_WCZESNIEJSZE,
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Przedsięwzięcia",
                pozycje=(
                    PoleWejscia(nazwa="koniec_roku_pierwszego_wydatku", etykieta="Rok pierwszego wydatku", podpowiedz="Podaj 31 grudnia tego roku, na przykład 31.12.2025."),
                    PoleWejscia(nazwa="wydatki", etykieta="Wydatki z VAT"),
                    PoleWejscia(nazwa="vat_odliczony", etykieta="VAT odliczony"),
                    PoleWejscia(nazwa="dofinansowanie_i_zwroty", etykieta="Dofinansowanie i zwroty"),
                    PoleWejscia(nazwa="ujete_gdzie_indziej", etykieta="Ujête gdzie indziej"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.doliczenie_termo_zglos",
        nazwa="Zgłoś doliczenie termomodernizacji",
        opis=(
            "Zwrot wydatków albo przedsięwzięcie zakończone po terminie. "
            "Zgłoszenie nic nie dolicza, doliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieDoliczeniaTermo,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="wczesniejsze",
                etykieta="Ulga odliczana przed używaniem programu",
                nazwy=_NAZWY_WCZESNIEJSZE,
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Przedsięwzięcia",
                pozycje=(
                    PoleWejscia(nazwa="koniec_roku_pierwszego_wydatku", etykieta="Rok pierwszego wydatku", podpowiedz="Podaj 31 grudnia tego roku, na przykład 31.12.2025."),
                    PoleWejscia(nazwa="zwrot_w_roku", etykieta="Zwrot wydatków w tym roku, w złotych z groszami"),
                    PoleWejscia(nazwa="prace_trwaja", etykieta="Prace jeszcze trwają"),
                    PoleWejscia(
                        nazwa="dzien_zakonczenia",
                        etykieta="Dzień zakończenia prac",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(
                        nazwa="doliczono_poza_programem",
                        etykieta="Doliczono w zeznaniach spoza programu",
                    ),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_zabytki_zglos",
        nazwa="Zgłoś ulgę na zabytki",
        opis=(
            "Wydatki na zabytek nieruchomy wpisany do rejestru albo ewidencji. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieZabytki,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="dzien_zlozenia_zeznania",
                etykieta="Dzień złożenia zeznania",
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Wydatki na zabytek",
                pozycje=(
                    PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj wydatku", nazwy=_NAZWY_RODZAJU_ZABYTKU),
                    PoleWejscia(nazwa="wydatki", etykieta="Wydatki z VAT"),
                    PoleWejscia(nazwa="vat_odliczony", etykieta="VAT odliczony"),
                    PoleWejscia(nazwa="wylaczone", etykieta="Wydatki wyłączone z ulgi"),
                    PoleWejscia(
                        nazwa="wlasciciel_w_dniu_wydatku",
                        etykieta="Byłeś właścicielem albo współwłaścicielem w dniu wydatku",
                    ),
                    PoleWejscia(
                        nazwa="pozwolenie",
                        etykieta="Było pozwolenie konserwatora (tylko prace)",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(
                        nazwa="dzien_zaswiadczenia",
                        etykieta="Dzień zaświadczenia konserwatora (tylko prace)",
                        nieobowiazkowe=True,
                    ),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.doliczenie_zabytki_zglos",
        nazwa="Zgłoś doliczenie z zabytków",
        opis=(
            "Zwrot wydatków na zabytek, za które odliczono ulgę w poprzednim zeznaniu. "
            "Zgłoszenie nic nie dolicza, doliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieDoliczeniaZabytki,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="wczesniejsze", etykieta="Ulga odliczana przed używaniem programu", nazwy=_NAZWY_WCZESNIEJSZE),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Zwroty wydatków na zabytki",
                pozycje=(
                    PoleWejscia(nazwa="rok_odliczenia", etykieta="Rok, w którym wykazano wydatek"),
                    PoleWejscia(nazwa="zwrot_wydatkow", etykieta="Zwrot wydatków, w złotych z groszami"),
                    PoleWejscia(
                        nazwa="doliczono_poza_programem",
                        etykieta="Doliczono w zeznaniach spoza programu",
                    ),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_asi_zglos",
        nazwa="Zgłoś ulgę na udziały w ASI",
        opis=(
            "Wydatki na udziały w alternatywnej spółce inwestycyjnej albo w spółce, w której ASI ma udziały. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieAsi,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Nabycia udziałów",
                pozycje=(
                    PoleWejscia(nazwa="cel", etykieta="Czyje udziały", nazwy=_NAZWY_CELU_ASI),
                    PoleWejscia(nazwa="dzien_nabycia", etykieta="Dzień zakupu"),
                    PoleWejscia(nazwa="wydatki", etykieta="Zapłacono za udziały", podpowiedz="Nie wpisuj udziałów sprzedanych przed końcem roku."),
                    PoleWejscia(
                        nazwa="udzial_asi",
                        etykieta="Udział ASI w tej spółce",
                        podpowiedz="Ułamek, na przykład 0,05 to 5 %. Puste przy alternatywnej spółce inwestycyjnej.",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(
                        nazwa="dzien_osiagniecia_progu",
                        etykieta="Dzień, w którym ASI doszła do 5 %",
                        podpowiedz="Zostaw puste, jeśli tego nie było.",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(
                        nazwa="srodki_europejskie",
                        etykieta="ASI ma wspólnika z pieniędzmi z UE?",
                        podpowiedz="Chodzi o środki na inwestycje venture capital.",
                    ),
                    PoleWejscia(nazwa="umowa_inwestycyjna", etykieta="Jest umowa inwestycyjna z ASI?"),
                    PoleWejscia(nazwa="bez_powiazan_2_lata", etykieta="Bez powiązań z ASI przez 2 lata?"),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.doliczenie_asi_zglos",
        nazwa="Zgłoś zbycie udziałów ASI",
        opis=(
            "Zbycie udziałów, od których odliczono ulgę. "
            "Zgłoszenie nic nie dolicza, doliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieZbyciaAsi,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="wczesniejsze",
                etykieta="Ulga odliczana przed używaniem programu",
                nazwy=_NAZWY_WCZESNIEJSZE,
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Zbyte udziały",
                pozycje=(
                    PoleWejscia(nazwa="dzien_nabycia", etykieta="Dzień zakupu"),
                    PoleWejscia(nazwa="dzien_zbycia", etykieta="Dzień sprzedaży"),
                    PoleWejscia(
                        nazwa="odliczono_na_zbyte",
                        etykieta="Odliczono na zbyte udziały, w złotych z groszami",
                    ),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_terminal_zglos",
        nazwa="Zgłoś ulgę na terminal płatniczy",
        opis=(
            "Wydatki na terminal płatniczy i obsługę płatności kartą. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieTerminal,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="tytul", etykieta="Podstawa ulgi", podpowiedz="Start płatności, koniec programu dopłat albo szybszy zwrot VAT.", nazwy=_NAZWY_TYTULU_TERMINALA),
            PoleWejscia(nazwa="wydatki", etykieta="Wydatki na terminal", podpowiedz="Z VAT, którego nie odliczasz, po odjęciu zwrotów."),
            PoleWejscia(
                nazwa="dzien_poczatku",
                etykieta="Dzień rozpoczęcia albo zakończenia programu",
                podpowiedz="Puste przy zwrocie VAT.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="zwolniony_z_kasy",
                etykieta="Zwolniony z obowiązku prowadzenia kasy rejestrującej",
            ),
            PoleWejscia(
                nazwa="terminal_w_12_miesiacach",
                etykieta="Terminal przyjmował płatności w ciągu 12 miesięcy przed ponownym rozpoczęciem",
            ),
            PoleWejscia(nazwa="maly_podatnik", etykieta="Mały podatnik z prawem do zwrotu VAT"),
            PoleWejscia(
                nazwa="rozliczenie_vat",
                etykieta="Rozliczasz VAT miesięcznie czy kwartalnie?",
                nazwy=_NAZWY_ROZLICZENIA_VAT,
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="okresy_zwrotu",
                etykieta="Liczba miesięcy albo kwartałów ze zwrotem VAT",
                podpowiedz="Policzysz je z rozliczeń VAT.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_licznik",
                etykieta="Udział: licznik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_mianownik",
                etykieta="Udział: mianownik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_wot_zglos",
        nazwa="Zgłoś ulgę na żołnierzy WOT",
        opis=(
            "Żołnierze terytorialnej służby wojskowej albo aktywnej rezerwy zatrudnieni na umowę o pracę. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieWot,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="wielkosc", etykieta="Wielkość firmy", nazwy=_NAZWY_WIELKOSCI),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Żołnierze zatrudnieni na umowę o pracę",
                pozycje=(
                    PoleWejscia(nazwa="pesel", etykieta="PESEL żołnierza"),
                    PoleWejscia(nazwa="sluzba_od", etykieta="Służba od"),
                    PoleWejscia(
                        nazwa="sluzba_do",
                        etykieta="Służba do",
                        podpowiedz="Koniec zostaw pusty, gdy służba trwa.",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(nazwa="zatrudniony_od", etykieta="Umowa o pracę od"),
                    PoleWejscia(
                        nazwa="zatrudniony_do",
                        etykieta="Umowa o pracę do",
                        podpowiedz="Koniec zostaw pusty, gdy umowa trwa.",
                        nieobowiazkowe=True,
                    ),
                    PoleWejscia(nazwa="placa_co_najmniej_minimalna", etykieta="Płaca co najmniej minimalna?"),
                    PoleWejscia(nazwa="wspolnik_spolki", etykieta="To wspólnik spółki?"),
                ),
            ),
            PoleWejscia(
                nazwa="udzial_licznik",
                etykieta="Udział: licznik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_mianownik",
                etykieta="Udział: mianownik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_robotyzacja_zglos",
        nazwa="Zgłoś ulgę na robotyzację",
        opis=(
            "Koszty robotyzacji, czyli robotów przemysłowych i urządzeń do nich. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieRobotyzacja,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="koszty",
                etykieta="Koszty robotyzacji w roku, w złotych z groszami",
                podpowiedz="Przy środkach trwałych wpisz odpisy z tego roku, nie cenę zakupu.",
            ),
            PoleWejscia(
                nazwa="koszty_wylaczone",
                etykieta="Koszty bez prawa do ulgi",
                podpowiedz="Tylko za 2026: emisje, paliwa kopalne, odpady. Od 2027 wpisz 0.",
            ),
            PoleWejscia(
                nazwa="zwrocone_lub_odliczone",
                etykieta="Zwrócone albo już odliczone", podpowiedz="Ta część nie wchodzi do ulgi.",
            ),
            PoleWejscia(
                nazwa="w_dochodzie_zwolnionym",
                etykieta="Koszty ujęte w dochodzie zwolnionym",
            ),
            PoleWejscia(
                nazwa="udzial_licznik",
                etykieta="Udział: licznik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_mianownik",
                etykieta="Udział: mianownik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.doliczenie_robotyzacja_zglos",
        nazwa="Zgłoś zbycie robota",
        opis=(
            "Zbycie środka trwałego przed końcem amortyzacji, od którego odliczono ulgę na robotyzację. "
            "Zgłoszenie nic nie dolicza, doliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieZbyciaRobota,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Zbyte składniki",
                pozycje=(
                    PoleWejscia(nazwa="dzien_zbycia", etykieta="Dzień zbycia"),
                    PoleWejscia(
                        nazwa="koniec_amortyzacji",
                        etykieta="Koniec amortyzacji",
                        podpowiedz="Przy leasingu koniec podstawowego okresu umowy.",
                    ),
                    PoleWejscia(
                        nazwa="rok_odliczenia",
                        etykieta="Rok zeznania, w którym odliczono ulgę",
                    ),
                    PoleWejscia(
                        nazwa="odliczono_od_skladnika",
                        etykieta="Ulga odliczona na ten składnik, w złotych z groszami",
                    ),
                ),
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_ekspansja_zglos",
        nazwa="Zgłoś ulgę na zwiększenie przychodów",
        opis=(
            "Koszty zwiększenia przychodów poniesione w 2026 r. na produkty wytworzone przez podatnika. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieEkspansja,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="koszty", etykieta="Koszty zwiększenia przychodów, w złotych z groszami"),
            PoleWejscia(nazwa="zwrocone_lub_odliczone", etykieta="Zwrócone albo już odliczone", podpowiedz="Ta część nie wchodzi do ulgi."),
            PoleWejscia(nazwa="w_dochodzie_zwolnionym", etykieta="Ujęte w dochodzie zwolnionym", podpowiedz="Koszty działalności w strefie albo z decyzją o wsparciu."),
            PoleWejscia(
                nazwa="udzial_licznik",
                etykieta="Udział: licznik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_mianownik",
                etykieta="Udział: mianownik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.doliczenie_ekspansja_zglos",
        nazwa="Zgłoś doliczenie ze zwiększenia przychodów",
        opis=(
            "Przychody ze sprzedaży produktów w dwóch latach po kosztach zwiększenia przychodów. "
            "Zgłoszenie nic nie dolicza, doliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieWzrostu,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(
                nazwa="rok",
                etykieta="Drugi rok po kosztach",
                podpowiedz="Za ten rok składasz zeznanie, w którym doliczenie wchodzi do podstawy.",
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(nazwa="wczesniejsze", etykieta="Ulga odliczana przed używaniem programu", nazwy=_NAZWY_WCZESNIEJSZE),
            PoleWejscia(
                nazwa="przychody_bazowe",
                etykieta="Przychody ze sprzedaży produktów na koniec roku przed kosztami, w złotych z groszami",
            ),
            PoleWejscia(
                nazwa="przychody_rok_pierwszy",
                etykieta="Przychody ze sprzedaży produktów w roku kosztów, w złotych z groszami",
            ),
            PoleWejscia(
                nazwa="przychody_rok_drugi",
                etykieta="Przychody ze sprzedaży produktów w drugim roku, w złotych z groszami",
            ),
            PoleWejscia(
                nazwa="nowe_produkty_rok_pierwszy",
                etykieta="Produkty dotąd nieoferowane w roku kosztów",
            ),
            PoleWejscia(
                nazwa="nowe_produkty_rok_drugi",
                etykieta="Produkty dotąd nieoferowane w drugim roku",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_sponsoring_zglos",
        nazwa="Zgłoś ulgę na sponsoring",
        opis=(
            "Koszty sponsoringu sportu, kultury albo nauki. "
            "Zgłoszenie nic nie odlicza, odliczenie liczy zapis do zeznania"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=ZgloszenieSponsoring,
        wykonaj=usluga_ulgi_firmy.zglos_ulge,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy", podpowiedz="Rok, za który składasz zeznanie, na przykład 2026."),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="zalozyciel_uczelni",
                etykieta="Jesteś założycielem uczelni niepublicznej",
            ),
            PoleWejscia(
                nazwa="pozycje",
                etykieta="Koszty sponsoringu",
                pozycje=(
                    PoleWejscia(nazwa="cel", etykieta="Na co przekazano", nazwy=_NAZWY_CELU_SPONSORINGU),
                    PoleWejscia(nazwa="kwota", etykieta="Koszt sponsoringu, w złotych z groszami"),
                    PoleWejscia(nazwa="zwrocone_lub_odliczone", etykieta="Koszt zwrócony albo odliczony"),
                    PoleWejscia(
                        nazwa="umowa_z_uczelnia",
                        etykieta="Umowa z uczelnią (tylko nauka)",
                        nieobowiazkowe=True,
                    ),
                ),
            ),
            PoleWejscia(
                nazwa="udzial_licznik",
                etykieta="Udział: licznik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="udzial_mianownik",
                etykieta="Udział: mianownik",
                podpowiedz="Wypełnij, gdy udział zmienił się w roku. Swój udział kosztów zapisz jako 1 i 1.",
                nieobowiazkowe=True,
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_ZGLOSZENIA,
        cofa_operacja=CofaOperacja(operacja="pit.ulga_zgloszenie_cofnij", pole_polecenia="id", pole_wyniku="id"),
    ),
    Operacja(
        klucz="pit.ulga_zgloszenie_cofnij",
        nazwa="Cofnij zgłoszenie ulgi",
        opis="Cofnięcie zdejmuje zgłoszenie z listy, a wpis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijZgloszenie,
        wykonaj=usluga_ulgi_firmy.cofnij_zgloszenie,
        pola=(
            PoleWejscia(nazwa="id", etykieta="Numer zgłoszenia"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie),
        cofniecie=_COFNIECIE_WPISU,
    ),
)

_NAZWY_ULG = (
    (Ulga.BR, "BR, centrum badawczo-rozwojowe"),
    (Ulga.PROTOTYP, "Prototyp"),
    (Ulga.ZWIEKSZENIE_PRZYCHODOW, "Zwiększenie przychodów"),
    (Ulga.TERMOMODERNIZACJA, "Termomodernizacja"),
    (Ulga.ZABYTKI, "Zabytki"),
    (Ulga.TERMINAL, "Terminal"),
    (Ulga.WOT, "WOT"),
    (Ulga.ROBOTYZACJA, "Robotyzacja"),
    (Ulga.ASI, "ASI"),
)
_COFNIECIE_HISTORII = "Cofnij wpis i wpisz go od nowa."
_COFNIECIE_WPISU_HISTORII = "Wpisz ulgę jeszcze raz."


def _zdanie_historii(z: ZapisanaHistoria) -> str:
    return z.zdanie


type OperacjaHistorii = (
    Operacja[WpiszHistorie, ZapisanaHistoria, Never, Never]
    | Operacja[CofnijHistorie, ZapisanaHistoria, Never, Never]
)

OPERACJE_HISTORII_ULG: tuple[OperacjaHistorii, ...] = (
    Operacja(
        klucz="pit.ulga_historia_wpisz",
        nazwa="Wpisz ulgę sprzed programu",
        opis=(
            "Ulga z roku rozliczonego poza programem. Wpisz całą kwotę i to, ile z niej odliczono poza programem. "
            "Odliczenie dotyczy roku powstania, a zapis nie zmienia zeznań z programu"
        ),
        skutek=Skutek.ZAPIS,
        polecenie=WpiszHistorie,
        wykonaj=usluga_ulgi_historia.wpisz_historie,
        pola=(
            PoleWejscia(nazwa="ulga", etykieta="Ulga", nazwy=_NAZWY_ULG),
            PoleWejscia(nazwa="rok_powstania", etykieta="Rok, w którym powstała"),
            PoleWejscia(
                nazwa="rok_pierwszego_wydatku",
                etykieta="Rok pierwszego wydatku",
                podpowiedz="Tylko dla termomodernizacji. Dla pozostałych ulg zostaw puste.",
                nieobowiazkowe=True,
            ),
            PoleWejscia(
                nazwa="wspolnik_id",
                etykieta="Wspólnik",
                podpowiedz="Wybierz tylko w spółce cywilnej.",
                nieobowiazkowe=True,
                wybory=_wybory_wspolnikow,
            ),
            PoleWejscia(
                nazwa="kwota",
                etykieta="Cała kwota ulgi",
                podpowiedz=(
                    "Nie wpisuj termomodernizacji nieskończonej w 3 lata, której termin minął, "
                    "ani ekspansji bez wzrostu sprzedaży."
                ),
            ),
            PoleWejscia(
                nazwa="odliczono",
                etykieta="Ile już odliczono",
                podpowiedz="Poza programem. Wpisz 0, gdy nic nie odliczono.",
            ),
        ),
        wynik=WynikKarta(zdanie=_zdanie_historii),
        cofniecie=_COFNIECIE_HISTORII,
        cofa_operacja=CofaOperacja(
            operacja="pit.ulga_historia_cofnij", pole_polecenia="ulga_kwota_id", pole_wyniku="ulga_kwota_id"
        ),
    ),
    Operacja(
        klucz="pit.ulga_historia_cofnij",
        nazwa="Cofnij ulgę sprzed programu",
        opis="Cofnięcie zdejmuje wpis i jego odliczenie z roku powstania, a zapis zostaje w bazie",
        skutek=Skutek.ZAPIS,
        polecenie=CofnijHistorie,
        wykonaj=usluga_ulgi_historia.cofnij_historie,
        pola=(
            PoleWejscia(nazwa="ulga_kwota_id", etykieta="Numer wpisu"),
            PoleWejscia(nazwa="powod", etykieta="Powód cofnięcia"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_historii),
        cofniecie=_COFNIECIE_WPISU_HISTORII,
    ),
)
