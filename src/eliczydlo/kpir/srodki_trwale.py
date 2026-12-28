"""Ewidencja środków trwałych i WNiP — amortyzacja liniowa, miesięczne
odpisy księgowane do KPIR kol. 15.

Ewidencja OSOBNA od remanentu — 
: "środki trwałe (sprzęt, maszyny, samochód) NIE wchodzą do
spisu z natury. To dwie różne ewidencje."
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import BankError, KpirError, NieprawidloweDaneError, PodatkiError

from eliczydlo.core import db, dziennik, zegar
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.kpir import kst as kst_slownik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kursy import nbp as kursy_nbp
from eliczydlo.podatki import amortyzacja_stawki, rejestr_regul
from eliczydlo.podatki import profil as podatki_profil

_GROSZ = Decimal("0.01")

#: Metody amortyzacji z art. 22i (liniowa), art. 22k ust. 1 (degresywna) i art. 22k ust. 7
#: (jednorazowa). Wartości zgodne z CHECK-iem migracji 0124.
METODY_AMORTYZACJI = ("liniowa", "degresywna", "jednorazowa")

#: Rodzaje WNiP według okresów z art. 22m ust. 1 ustawy o PIT; wartość to klucz okresu w rejestrze.
#: Te same napisy są w kolumnie `rodzaj_wnip` (migracja 0125).
RODZAJE_WNIP = {
    "licencja_program": rejestr_regul.WNIP_OKRES_LICENCJA_PROGRAM,
    "licencja_film_emisja": rejestr_regul.WNIP_OKRES_LICENCJA_FILM_EMISJA,
    "prace_rozwojowe": rejestr_regul.WNIP_OKRES_PRACE_ROZWOJOWE,
    "pozostale": rejestr_regul.WNIP_OKRES_POZOSTALE,
}

#: Opisy rodzajów WNiP dla okna i strony (jeden tekst, nie dwa).
OPISY_RODZAJOW_WNIP = {
    "licencja_program": "licencja na program komputerowy",
    "licencja_film_emisja": "licencja na film albo emisję",
    "prace_rozwojowe": "prace rozwojowe",
    "pozostale": "pozostałe WNiP",
}

#: Kategorie samochodu osobowego z art. 23 ust. 1 pkt 4 lit. a–c, z kluczem limitu w rejestrze.
#: Odpowiedź „to nie jest samochód osobowy” przy KŚT 745. W ewidencji zostaje jako brak kategorii.
SAMOCHOD_NIEOSOBOWY = "nie_osobowy"
KATEGORIE_SAMOCHODU = {
    "a": rejestr_regul.SAMOCHOD_LIMIT_KAT_A,
    "b": rejestr_regul.SAMOCHOD_LIMIT_KAT_B,
    "c": rejestr_regul.SAMOCHOD_LIMIT_KAT_C,
}


#: Symbole KŚT samochodów, przy których likwidacji program pyta o ubezpieczenie dobrowolne (art. 23 ust. 1 pkt 48
#: ustawy o PIT, art. 16 ust. 1 pkt 50 ustawy o CIT): strata z utraty lub likwidacji samochodu nie jest kosztem,
#: jeśli samochód nie był objęty ubezpieczeniem dobrowolnym. Obejmuje samochody osobowe, ciężarowe i specjalne oraz
#: autobusy i samochody elektryczne (744, 745). Czy te dwa są „samochodami” w rozumieniu przepisu, rozstrzyga
#: podatnik przez odpowiedź, a program o tym nie zgaduje.
SYMBOLE_SAMOCHODOW_UBEZPIECZENIE = ("741", "742", "743", "744", "745")


def samochod_wymaga_ubezpieczenia(kst: str) -> bool:
    """Czy składnik o tym symbolu KŚT jest samochodem, którego likwidacja wymaga odpowiedzi o ubezpieczeniu."""
    return kst_slownik.symbol_wykazu(kst).startswith(SYMBOLE_SAMOCHODOW_UBEZPIECZENIE)


def podstawa_limitu_samochodu(ksiegi_handlowe: bool) -> str:
    """Przepis, z którego liczy się limit samochodu osobowego, do etykiet ekranu: spółka z art. 16 ust. 1 pkt 4 CIT,
    JDG z art. 23 ust. 1 pkt 4 PIT. Odpowiedź o samochód osobowy jest ta sama, zmienia się tylko przepis w napisie."""
    return "art. 16 ust. 1 pkt 4 ustawy o CIT" if ksiegi_handlowe else "art. 23 ust. 1 pkt 4"


def klucz_limitu_kategorii(kategoria: str, data_przyjecia: date) -> str:
    """Klucz limitu z art. 23 ust. 1 pkt 4 dla kategorii i daty wprowadzenia samochodu do ewidencji.

    Art. 30 ustawy z 2.12.2021 zostawia przepisy dotychczasowe dla pojazdów wprowadzonych przed
    1.01.2026, więc lit. c ma tam 150 000 zł, a nie 100 000 zł. Limit idzie za datą wprowadzenia,
    a nie za miesiącem odpisu, bo ta data o przepisie decyduje na cały czas amortyzacji."""
    if kategoria == "c" and data_przyjecia < rejestr_regul.NOWE_LIMITY_SAMOCHODU_OD:
        return rejestr_regul.SAMOCHOD_LIMIT_KAT_C_PRZED_2026
    return KATEGORIE_SAMOCHODU[kategoria]


def _sprawdz_kategorie_samochodu(kst: str, kategoria: str | None) -> None:
    """Kategoria lit. a–c musi być znana i dotyczyć samochodu osobowego: KŚT 741 zawsze, KŚT 745 tylko z kategorią
    (art. 23 ust. 1 pkt 4 ustawy o PIT). Przyjęcie i uzupełnienie kategorii idą tą samą regułą, więc zmiana
    jednej z nich nie rozjedzie się z drugą."""
    if kategoria is None:
        return
    if kategoria not in KATEGORIE_SAMOCHODU:
        raise NieprawidloweDaneError(
            f"Nieznana kategoria samochodu {kategoria!r}. Dozwolone: {', '.join(KATEGORIE_SAMOCHODU)}.",
            kod="kpir.kategoria_nieznana",
        )
    if not kst_slownik.jest_samochod_osobowy(kst, kategoria):
        raise NieprawidloweDaneError(
            "Kategoria z art. 23 ust. 1 pkt 4 ustawy o PIT (JDG) albo art. 16 ust. 1 pkt 4 ustawy o CIT (spółka) "
            "dotyczy wyłącznie samochodu osobowego (KŚT 741 albo elektryczny 745).",
            kod="kpir.kategoria_nie_samochod_osobowy",
        )


#: Grupy KŚT, dla których działają metody przyspieszone (art. 22k ust. 1 i 7): grupy 3–6 i 8
#: oraz środki transportu (grupa 7), z wyłączeniem samochodów osobowych.
_GRUPY_PRZYSPIESZONE = ("3", "4", "5", "6", "7", "8")

#: Limit wartości, do którego art. 22j pozwala na krótszy okres dla używanego składnika
#: grup 3–6 i 8: 25 000 zł i 50 000 zł (art. 22j ust. 1 pkt 1 lit. a i b).
_PROG_UZYWANEGO_24M = Decimal("25000")
_PROG_UZYWANEGO_36M = Decimal("50000")

#: Słownik `TNabycia` ze schemy `JPK_ST(1)` (G_6) — kody i ich znaczenie.
#: Trzymany tutaj, przy ewidencji, a nie tylko w generatorze: to jest
#: pytanie zadawane przy PRZYJĘCIU środka, a nie przy generowaniu pliku
#: rok później.
SPOSOBY_NABYCIA = {
    "S": "umowa sprzedaży",
    "D": "darowizna",
    "N": "wkład niepieniężny",
    "W": "wytworzenie",
    "F": "faktura VAT",
    "I": "inne",
}

#: Wybór między G_2 (środek trwały) a G_3 (wartość niematerialna i
#: prawna) w `xsd:choice` schemy — patrz `jpk/st.py`.
RODZAJE_SKLADNIKA = {
    "srodek_trwaly": "środek trwały",
    "wnip": "wartość niematerialna i prawna",
}


def _waliduj_dane_jpk_st(
    rodzaj_skladnika: str | None,
    sposob_nabycia: str | None,
) -> None:
    """Kody muszą pochodzić ze słowników schemy — literówka wychwycona
    przy przyjęciu środka jest darmowa, ta sama literówka wychwycona rok
    później przez walidację XSD kosztuje szukanie, skąd się wzięła."""
    if rodzaj_skladnika is not None and rodzaj_skladnika not in RODZAJE_SKLADNIKA:
        raise ValueError(
            f"Nieznany rodzaj składnika {rodzaj_skladnika!r}. Dozwolone: "
            f"{', '.join(RODZAJE_SKLADNIKA)}."
        )
    if sposob_nabycia is not None and sposob_nabycia not in SPOSOBY_NABYCIA:
        opis = ", ".join(f"{k} ({v})" for k, v in SPOSOBY_NABYCIA.items())
        raise ValueError(f"Nieznany sposób nabycia {sposob_nabycia!r}. Dozwolone: {opis}.")


def _placowka_opiekunczo_wychowawcza(kst: str) -> bool:
    """KST 110 z Wykazu (2,5 %): budynki placówek opiekuńczo-wychowawczych i domów opieki społecznej bez opieki
    medycznej. Jedyny symbol 11x, który jest amortyzowany."""
    return kst_slownik.symbol_wykazu(kst).startswith("110")


def _wymaga_potwierdzenia_placowki(kst: str, rodzaj_skladnika: str | None) -> bool:
    """KST 110 (nie WNiP) nie dostaje odpisu bez potwierdzenia placówki: sam symbol nie rozstrzyga, czy budynek
    jest placówką. Ta jedna reguła stoi przy przyjęciu, uzupełnieniu i odpisie, żeby nie rozjechały się trzy miejsca."""
    return rodzaj_skladnika != "wnip" and _placowka_opiekunczo_wychowawcza(kst)


def _komunikat_brak_potwierdzenia_placowki(srodek_trwaly_id: int, kst: str) -> str:
    return (
        f"KŚT {kst} dotyczy budynków placówek opiekuńczo-wychowawczych i domów opieki społecznej bez opieki "
        "medycznej (Wykaz, 2,5 %). Odpisu nie liczy się, dopóki nie potwierdzisz, że składnik należy do takiej "
        f"placówki. Potwierdź poleceniem `srodki-trwale uzupelnij --id {srodek_trwaly_id} --rok-eksportu RRRR "
        "--potwierdzam-placowke`, w oknie „Uzupełnij kartotekę” albo na stronie środków trwałych, a potem "
        "zaksieguj odpis."
    )


def brak_potwierdzenia_placowki(kst: str, rodzaj_skladnika: str | None, potwierdzenie_placowki: int | None) -> bool:
    """Czy odpis jest wstrzymany, bo KST 110 nie ma potwierdzenia placówki. Ta sama reguła co przy odpisie."""
    return _wymaga_potwierdzenia_placowki(kst, rodzaj_skladnika) and potwierdzenie_placowki is None


def kst_nieamortyzowany(kst: str) -> bool:
    """Budynki i lokale mieszkalne (KST 11x poza 110, 122) nie podlegają amortyzacji (art. 22c pkt 2
    ustawy o PIT). Program nie przyjmuje ich do ewidencji i nie liczy dla nich odpisu, nawet
    przy jawnie podanej stawce. KST 110 jest amortyzowany (Wykaz, 2,5 %), tylko przy potwierdzeniu placówki."""
    symbol = kst_slownik.symbol_wykazu(kst)
    return symbol.startswith(("11", "122")) and not _placowka_opiekunczo_wychowawcza(kst)


def _komunikat_nieamortyzowany(kst: str) -> str:
    return (
        f"KŚT {kst} to budynek albo lokal mieszkalny. Taki składnik nie podlega amortyzacji "
        "(art. 22c pkt 2 ustawy o podatku dochodowym), więc nie przyjmuje się go do ewidencji "
        "i nie liczy się dla niego odpisu. Koszt ujmij zgodnie z przepisami, a nie jako odpis."
    )


#: Rodzaje stawki podanej wprost przy przyjęciu (migracja 0318): `obnizona` to stawka niższa
#: od Wykazu (art. 22i ust. 5), `indywidualna` to stawka art. 22j. Bez podania stawka jest
#: z Wykazu albo, dla składnika sprzed migracji, oceniana po wartości.
RODZAJE_STAWKI: dict[str, str] = {
    "obnizona": "obniżona (art. 22i ust. 5)",
    "indywidualna": "indywidualna (art. 22j)",
}


def _sprawdz_rodzaj_stawki(
    rodzaj: str,
    kst: str,
    data_przyjecia: date,
    stawka: Decimal,
    podana: Decimal | None,
    rodzaj_skladnika: str | None,
    metoda: str,
    samochod_osobowy: bool,
) -> None:
    """Odmawia rodzaju stawki, którego program nie może poprawnie zapisać: bez stawki podanej
    wprost, przy WNiP albo przy odpisie jednorazowym. Obniżona musi być niższa od stawki Wykazu, do której
    należy składnik (przy dwóch stawkach w symbolu: pozycji samochodu osobowego, a bez kategorii niższej z obu),
    bo inaczej nie jest obniżeniem z art. 22i ust. 5."""
    if rodzaj not in RODZAJE_STAWKI:
        raise ValueError(f"Nieznany rodzaj stawki {rodzaj!r}. Dozwolone: {', '.join(RODZAJE_STAWKI)}.")
    if podana is None or rodzaj_skladnika == "wnip" or metoda == "jednorazowa":
        raise KpirError(
            "Rodzaj stawki dotyczy stawki podanej wprost przy środku liniowym, nie WNiP ani "
            "odpisie jednorazowym.",
            kod="kpir.rodzaj_stawki_bez_stawki",
        )
    if rodzaj == "obnizona":
        wykaz = kst_slownik.stawka_obnizki_odniesienia(kst, data_przyjecia, samochod_osobowy)
        if not stawka < wykaz:
            raise KpirError(
                f"Stawka obniżona ({stawka}) musi być niższa od stawki z Wykazu ({wykaz}) "
                "(art. 22i ust. 5 ustawy o PIT).",
                kod="kpir.stawka_nie_obnizona",
            )


def _sprawdz_roznice_w_kpir_przed_przyjeciem(conn: sqlite3.Connection, faktura_zakupu_id: int, data_przyjecia: date) -> None:
    """Zapłata z różnicą kursową z dnia nie późniejszego niż przyjęcie, już wpisana do KPiR, zostaje w KPiR jako koszt
    albo przychód, a wartość początkowa jej nie zawiera (art. 22g ust. 5 ustawy o PIT). Przyjęcie z taką zapłatą
    odmawia przed zapisem, bo nie da się go pogodzić z korektą ceny nabycia. Zapłata bez wpisu KPiR (za środek
    zapłacony przed przyjęciem, po jawnej zgodzie) koryguje cenę nabycia i nie blokuje przyjęcia."""
    wiersz = conn.execute(
        "SELECT data_platnosci FROM roznica_kursowa WHERE faktura_zakupu_id = ? AND data_platnosci <= ? "
        "AND kpir_wpis_id IS NOT NULL ORDER BY id LIMIT 1",
        (faktura_zakupu_id, data_przyjecia.isoformat()),
    ).fetchone()
    if wiersz is not None:
        raise KpirError(
            f"Faktura zakupu id={faktura_zakupu_id} ma różnicę kursową z {wiersz[0]} zapisaną w KPiR, a środek "
            f"przyjmuje się {data_przyjecia.isoformat()}, czyli po tej zapłacie. Różnica naliczona do dnia przyjęcia "
            "koryguje cenę nabycia (art. 22g ust. 5 ustawy o PIT), a tej korekty program nie robi, więc środka nie "
            "przyjmuje się. Co zrobić: cofnij przypisanie poleceniem `bank cofnij-przypisanie`, przyjmij środek, "
            "a potem przypisz zapłatę ponownie.",
            kod="kpir.srodek_roznica_w_kpir",
        )


def _sprawdz_zgodnosc_z_korekta_vat(
    conn: sqlite3.Connection, faktura_zakupu_id: int, data_przyjecia: date, wartosc_poczatkowa: Decimal
) -> bool:
    """Zwraca `True`, gdy zapisane oddanie trzeba wyrównać do ewidencji (zmiana przeznaczenia wypada przed
    przyjęciem). Oddanie zapisane w `rejestr_vat_srodek_korekty` musi zgadzać się z datą przyjęcia, którą zapisuje ewidencja.
    Rozjazd zablokowałby każdy JPK, więc program odmawia przed zapisem środka. Przy zmianie przeznaczenia wyrównanie
    to `korekty-vat oddanie-popraw` (`uslugi.korekty_vat.popraw_oddanie_korekty`), a bez zmiany, gdy oddanie pochodzi
    z danych środka, `korekty-vat dane-srodka` (`uslugi.korekty_vat.zapisz_dane_srodka`)."""
    zapisane = conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if zapisane is None or zapisane[0] is None:
        return False
    rok, miesiac = zapisane[0], zapisane[1]
    if rok == data_przyjecia.year and (miesiac is None or miesiac == data_przyjecia.month):
        return False
    wczesniejsza = conn.execute(
        "SELECT MIN(data_zmiany) FROM rejestr_vat_zmiana_przeznaczenia WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()[0]
    if wczesniejsza is None:
        raise KpirError(
            f"Faktura #{faktura_zakupu_id} ma zapisane dane środka z oddaniem {rok}"
            f"{'' if miesiac is None else f'-{miesiac:02d}'}, a środek ma przyjęcie {data_przyjecia.isoformat()}. "
            "Nic nie zapisano. Najpierw popraw dane środka: "
            f"`korekty-vat dane-srodka --faktura-zakup {faktura_zakupu_id} --rok-oddania {data_przyjecia.year}` "
            f"(dla wartości do 15 000 zł także `--miesiac-oddania {data_przyjecia.month}`, dla wyższej "
            "`--nieruchomosc tak|nie`), potem przyjmij środek.",
            kod="kpir.srodek_kolidje_z_korekta_vat",
        )
    if date.fromisoformat(wczesniejsza) < _poczatek_okresu_korekty(
        conn, faktura_zakupu_id, data_przyjecia, wartosc_poczatkowa
    ):
        # Zmiana przed początkiem okresu korekty z przyjęcia: program jej nie liczy i zostaje do ręcznego rozliczenia
        # w okresie zmiany (`korekty_vat.korekty_zmiany_przeznaczenia` odmawia tego okresu). Przyjęcie z prawdziwa datą
        # przechodzi, a zapisane oddanie zastępuje data z ewidencji.
        return True
    raise KpirError(
        f"Faktura #{faktura_zakupu_id} ma korektę zmiany przeznaczenia z oddaniem {rok}"
        f"{'' if miesiac is None else f'-{miesiac:02d}'}, a środek ma przyjęcie {data_przyjecia.isoformat()}. "
        "Nic nie zapisano. Najpierw wyrównaj oddanie korekty: "
        f"`korekty-vat oddanie-popraw --faktura-zakup {faktura_zakupu_id} --rok-oddania {data_przyjecia.year} "
        f"--miesiac-oddania {data_przyjecia.month}`, potem przyjmij środek.",
        kod="kpir.srodek_kolidje_z_korekta_vat",
    )


def _wyrownaj_oddanie_do_ewidencji(conn: sqlite3.Connection, faktura_zakupu_id: int, data_przyjecia: date) -> None:
    """Przyjęcie z datą z ewidencji zastępuje zapisane oddanie korekty, które wyprzedza zmianę przed przyjęciem.
    Pola zapisane zeruje się, bo ewidencja niesie oddanie (`korekty_vat._dane_srodka`). Stan przed i po idzie do dziennika."""
    przed = conn.execute(
        "SELECT rok_oddania, miesiac_oddania FROM rejestr_vat_srodek_korekty WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    conn.execute(
        "UPDATE rejestr_vat_srodek_korekty SET rok_oddania = NULL, miesiac_oddania = NULL WHERE faktura_zakupu_id = ?",
        (faktura_zakupu_id,),
    )
    dziennik.zapisz(
        conn,
        operacja="rejestr_vat_srodek_korekty_poprawiony",
        encja="rejestr_vat_srodek_korekty",
        encja_id=faktura_zakupu_id,
        dane_przed={"faktura_zakupu_id": faktura_zakupu_id, "rok_oddania": przed[0], "miesiac_oddania": przed[1]},
        dane_po={
            "faktura_zakupu_id": faktura_zakupu_id,
            "rok_oddania": data_przyjecia.year,
            "miesiac_oddania": data_przyjecia.month,
        },
    )


def _poczatek_okresu_korekty(
    conn: sqlite3.Connection, faktura_zakupu_id: int, data_przyjecia: date, wartosc_poczatkowa: Decimal
) -> date:
    """Pierwszy dzień okresu korekty z przyjęcia, tak jak liczy go `uslugi.korekty_vat`: dla małego środka (do progu
    z reguł, art. 91 ust. 7c) miesiąc przyjęcia, dla dużego rok (art. 91 ust. 2). Kpir nie importuje usług, więc to ta sama
    reguła na tych samych danych: data zakupu z rejestru VAT i wartość przyjmowana do ewidencji."""
    data_zakupu = conn.execute(
        "SELECT data_zakupu FROM rejestr_vat_zakup WHERE faktura_zakupu_id = ?", (faktura_zakupu_id,)
    ).fetchone()[0]
    prog = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date.fromisoformat(data_zakupu))
    if wartosc_poczatkowa <= prog:
        return date(data_przyjecia.year, data_przyjecia.month, 1)
    return date(data_przyjecia.year, 1, 1)


def _sprawdz_stawke_wykazu(
    kst: str,
    data_przyjecia: date,
    podana: Decimal | None,
    stawka: Decimal,
    metoda: str,
    uzywany: bool,
    rodzaj_skladnika: str | None,
) -> None:
    """Stawka podana wprost przy nowym środku z symbolem w Wykazie nie może być wyższa od Wykazu:
    podwyższenie z art. 22i ust. 2 wymaga przypadku, którego przy przyjęciu program nie wybiera za
    podatnika. Degresywna idzie od stawki z Wykazu (art. 22k ust. 1). Używany środek (art. 22j)
    i WNiP (art. 22m) mają stawkę indywidualną, więc tej reguły nie dotyczą."""
    if podana is None or uzywany or rodzaj_skladnika == "wnip" or metoda == "jednorazowa":
        return
    wiersze = kst_slownik.wiersze_wykazu(kst, data_przyjecia)
    if not wiersze:
        return
    dopuszczalne = {w.stawka for w in wiersze}
    if stawka > max(dopuszczalne):
        raise KpirError(
            f"Stawka {_procent_tekst(stawka)} jest wyższa niż stawka z Wykazu dla KŚT {kst!r} "
            f"({_procent_tekst(max(dopuszczalne))}). Podwyższenie wymaga przypadku z art. 22i ust. 2 "
            "ustawy o PIT, którego program nie wybiera za podatnika. Przyjmij według Wykazu, a stawkę "
            "podwyższ zmianą na rok (art. 22i ust. 9).",
            kod="kpir.stawka_wyzsza_niz_wykaz",
        )
    if metoda == "degresywna" and stawka not in dopuszczalne:
        raise KpirError(
            f"Odpis degresywny liczy się od stawki z Wykazu dla KŚT {kst!r} (art. 22k ust. 1 ustawy o PIT), "
            f"a podana stawka {_procent_tekst(stawka)} do niej nie należy. Podaj stawkę z Wykazu albo metodę "
            "liniową.",
            kod="kpir.degresywna_nie_z_wykazu",
        )


def _sprawdz_potwierdzenie_niemieszkalny(kst: str, rodzaj_skladnika: str | None, potwierdzam: bool) -> None:
    """Grupa 1 KST to budynki i lokale. Art. 22c pkt 2 wyłącza z amortyzacji budynki i lokale mieszkalne.
    Symbole 11x i 122 mówią, że są mieszkalne, więc odmawia ich wcześniej `kst_nieamortyzowany`. Tutaj
    trafiają pozostałe symbole grupy 1 (np. 10, 121), a symbol nie rozstrzyga o mieszkalności tego konkretnego
    budynku, więc program nie zgaduje i bez potwierdzenia odmawia. KST 110 ma własne potwierdzenie."""
    if rodzaj_skladnika == "wnip" or potwierdzam or _grupa(kst) != "1" or _placowka_opiekunczo_wychowawcza(kst):
        return
    raise KpirError(
        "Budynki i lokale amortyzuje się tylko wtedy, gdy nie są mieszkalne (art. 22c pkt 2 ustawy o PIT). "
        f"Symbol KŚT {kst!r} nie rozstrzyga, czy ten składnik jest mieszkalny: potwierdź, że nie jest budynkiem "
        "ani lokalem mieszkalnym (--potwierdzam-niemieszkalny).",
        kod="kpir.budynek_bez_potwierdzenia",
    )


def _sprawdz_potwierdzenie_placowki(kst: str, rodzaj_skladnika: str | None, potwierdzam: bool, stawka: Decimal) -> None:
    """KST 110 (Wykaz, 2,5 %): budynek placówki opiekuńczo-wychowawczej albo domu opieki społecznej bez opieki
    medycznej, z załącznika nr 1. Symbol tego nie mówi, więc program wymaga potwierdzenia i stawki 2,5 % podanej wprost."""
    if not _wymaga_potwierdzenia_placowki(kst, rodzaj_skladnika):
        return
    if stawka != Decimal("0.025"):
        raise KpirError(
            f"KŚT {kst!r} to pozycja 110 Wykazu z roczną stawką 2,5 %. Podaj 2,5 % (w wierszu poleceń `--stawka 0.025`).",
            kod="kpir.placowka_stawka",
        )
    if not potwierdzam:
        raise KpirError(
            "KŚT 110 dotyczy budynków placówek opiekuńczo-wychowawczych i domów opieki społecznej bez opieki "
            "medycznej z załącznika nr 1 do ustawy o PIT. Symbol tego nie mówi: potwierdź, że składnik jest "
            "budynkiem takiej placówki (--potwierdzam-placowke).",
            kod="kpir.placowka_bez_potwierdzenia",
        )


def przyjmij_srodek_trwaly(
    conn: sqlite3.Connection,
    nazwa: str,
    kst: str,
    data_przyjecia: date,
    wartosc_poczatkowa: Decimal,
    stawka_amortyzacji_roczna: Decimal | None = None,
    *,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
    faktura_zakupu_id: int | None = None,
    metoda: str = "liniowa",
    kategoria_samochodu: str | None = None,
    uzywany: bool = False,
    uprawnienie_jednorazowe: bool = False,
    rodzaj_wnip: str | None = None,
    rodzaj_stawki: str | None = None,
    kurs_euro: Decimal | None = None,
    potwierdzam_niemieszkalny: bool = False,
    potwierdzam_placowke: bool = False,
    odpisy_przed_programem: Decimal | None = None,
    odpisy_przed_programem_do: str | None = None,
    odpisy_przed_programem_zaliczone: Decimal | None = None,
) -> int:
    """Przyjmuje środek trwały albo WNiP do ewidencji.

    `potwierdzam_niemieszkalny`: składnik z grupy 1 KST (budynki i lokale) przyjmuje się tylko,
    gdy podatnik potwierdzi, że nie jest to budynek ani lokal mieszkalny (art. 22c pkt 2).

    `potwierdzam_placowke`: KST 110 (placówka opiekuńczo-wychowawcza) przyjmuje się ze stawką 2,5 % podaną
    wprost, gdy podatnik potwierdzi, że budynek należy do placówki z załącznika nr 1.

    `odpisy_przed_programem` i `odpisy_przed_programem_do`: suma odpisów z lat sprzed prowadzenia KPiR w programie i
    ostatni objęty nią miesiąc (RRRR-MM). Idą razem; raty do tego miesiąca nie wracają do planu.

    `kurs_euro`: średni kurs euro z art. 22k ust. 12 (dzień roboczy października roku
    poprzedzającego przyjęcie). Wymagany przy metodzie jednorazowej, bo od niego zależy
    limit 50 000 euro w złotych. Kurs pobiera warstwa usług.

    `rodzaj_wnip`: rodzaj WNiP z `RODZAJE_WNIP`. Wymagany przy WNiP, bo okres z art. 22m
    zależy od rodzaju. Zakres okresów z ust. 2 (krótszy okres z umowy dla licencji na film)
    nie jest obsługiwany: program odmawia każdego okresu krótszego niż minimum.

    `faktura_zakupu_id`: faktura zakupu, której ten środek jest kosztem
    (migracja 0068). Zamyka pozycję skrzynki tej faktury. Sprawdzenie, czy
    faktura istnieje i czy wartość nie jest za niska, robi usługa przed
    wywołaniem; tu tylko zapis klucza.

    Cztery ostatnie parametry są danymi, których wymaga `JPK_ST(1)`
    (migracja 0022) — `rodzaj_skladnika`, `data_nabycia` i
    `sposob_nabycia` są w strukturze WYMAGANE, `dokument_przyjecia`
    (G_5) opcjonalny. Tutaj wszystkie cztery są opcjonalne, bo ewidencja
    działa też bez nich — brak ujawnia się dopiero przy generowaniu
    JPK_ST, które wtedy odmawia (kod `jpk.brak_danych_srodka_trwalego`).
    Powód tej asymetrii jest praktyczny: środek trzeba dało się przyjąć i
    amortyzować także wtedy, gdy dokument nabycia jest jeszcze w drodze —
    ale nigdy kosztem zmyślenia daty w deklaracji."""
    if wartosc_poczatkowa <= 0:
        raise ValueError("Wartość początkowa musi być dodatnia.")
    if kst_nieamortyzowany(kst):
        raise KpirError(_komunikat_nieamortyzowany(kst), kod="kpir.kst_nieamortyzowany")
    _waliduj_dane_jpk_st(rodzaj_skladnika, sposob_nabycia)
    if metoda not in METODY_AMORTYZACJI:
        raise ValueError(
            f"Nieznana metoda amortyzacji {metoda!r}. Dozwolone: {', '.join(METODY_AMORTYZACJI)}."
        )
    if rodzaj_skladnika == "wnip":
        if rodzaj_wnip is None:
            raise KpirError(
                "Okres amortyzacji WNiP zależy od rodzaju składnika (art. 22m ust. 1 ustawy o PIT). "
                f"Podaj rodzaj: {', '.join(RODZAJE_WNIP)}.",
                kod="kpir.rodzaj_wnip_wymagany",
            )
        if rodzaj_wnip not in RODZAJE_WNIP:
            raise ValueError(
                f"Nieznany rodzaj WNiP {rodzaj_wnip!r}. Dozwolone: {', '.join(RODZAJE_WNIP)}."
            )
    elif rodzaj_wnip is not None:
        raise ValueError("Rodzaj WNiP dotyczy wyłącznie wartości niematerialnej i prawnej.")
    elektryczny = kst_slownik.symbol_wykazu(kst).startswith(kst_slownik.SYMBOL_SAMOCHOD_ELEKTRYCZNY)
    if elektryczny and kategoria_samochodu is None:
        raise KpirError(
            "KŚT 745 obejmuje także osobowe samochody elektryczne, a dla osobowego koszt odpisów ma limit "
            "(art. 23 ust. 1 pkt 4 ustawy o PIT, art. 16 ust. 1 pkt 4 ustawy o CIT). Podaj kategorię samochodu "
            f"osobowego albo „{SAMOCHOD_NIEOSOBOWY}”, gdy to nie jest samochód osobowy.",
            kod="kpir.samochod_elektryczny_bez_kategorii",
        )
    if kategoria_samochodu == SAMOCHOD_NIEOSOBOWY:
        if not elektryczny:
            raise ValueError(f"„{SAMOCHOD_NIEOSOBOWY}” podaje się tylko dla KŚT 745.")
        kategoria_samochodu = None
    _sprawdz_kategorie_samochodu(kst, kategoria_samochodu)
    samochod = kst_slownik.jest_samochod_osobowy(kst, kategoria_samochodu)
    # Odpowiedź o samochód osobowy zapisuje się przy przyjęciu, także „nieosobowy”: NULL oznacza, że nikt nie pytał.
    odpowiedz_osobowy: int | None = None
    if kst_slownik.symbol_wykazu(kst).startswith(
        (kst_slownik.SYMBOL_SAMOCHOD_OSOBOWY, kst_slownik.SYMBOL_SAMOCHOD_ELEKTRYCZNY)
    ):
        odpowiedz_osobowy = 1 if samochod else 0
    if metoda == "jednorazowa":
        if stawka_amortyzacji_roczna not in (None, Decimal("1")):
            raise ValueError("Przy jednorazowym odpisie stawka wynosi 100 %, bez podawania stawki.")
        stawka = Decimal("1")
    elif stawka_amortyzacji_roczna is None:
        if rodzaj_skladnika == "wnip":
            # Wykaz stawek dotyczy środków trwałych; okresy WNiP są w art. 22m, których
            # program nie zna, więc stawka WNiP nie może pochodzić z Wykazu po KŚT.
            raise KpirError(
                "Stawkę WNiP (art. 22m) trzeba podać wprost: Wykaz stawek dotyczy środków "
                "trwałych, a okresy dla WNiP program nie zna.",
                kod="kpir.stawka_wnip_wymagana",
            )
        stawka = kst_slownik.stawka_z_wykazu(kst, data_przyjecia)
    else:
        stawka = stawka_amortyzacji_roczna
    if not (Decimal("0") < stawka <= Decimal("1")):
        raise ValueError("Stawka amortyzacji roczna musi być w przedziale (0, 1].")
    if rodzaj_skladnika == "wnip" and metoda != "liniowa":
        # Art. 22k ust. 1 i 7 dotyczą maszyn, urządzeń i środków transportu, a odpis jednorazowy WNiP
        # do 10 000 zł wynika z art. 22f ust. 3, poza tą ewidencją. Dla WNiP zostaje metoda liniowa.
        raise KpirError(
            f"Metoda {metoda!r} dotyczy maszyn, urządzeń i środków transportu (art. 22k ust. 1 i 7 ustawy "
            "o PIT), nie WNiP. Dla WNiP wybierz metodę liniową.",
            kod="kpir.metoda_niedozwolona",
        )
    if kst_slownik.grunt_bez_wykazu(kst):
        raise KpirError(
            "Grunty nie podlegają amortyzacji (art. 22c pkt 1 ustawy o PIT), więc składnik z tym symbolem KŚT "
            "nie przyjmuje się z odpisami. Amortyzowane są tylko pozycje Wykazu, np. plantacje.",
            kod="kpir.grunt_nieamortyzowany",
        )
    _sprawdz_metode(metoda, kst, samochod, uprawnienie_jednorazowe)
    _sprawdz_stawke_wykazu(kst, data_przyjecia, stawka_amortyzacji_roczna, stawka, metoda, uzywany, rodzaj_skladnika)
    _sprawdz_potwierdzenie_niemieszkalny(kst, rodzaj_skladnika, potwierdzam_niemieszkalny)
    _sprawdz_potwierdzenie_placowki(kst, rodzaj_skladnika, potwierdzam_placowke, stawka)
    if metoda == "degresywna":
        _sprawdz_wspolczynnik_degresywny(data_przyjecia)
    if metoda == "jednorazowa":
        _sprawdz_limit_jednorazowy(conn, data_przyjecia.year, wartosc_poczatkowa, kurs_euro)
    # Okres z art. 22m dotyczy każdej WNiP, także używanej, więc WNiP idzie tą drogą zamiast
    # art. 22j, który dotyczy wyłącznie środków trwałych.
    if rodzaj_stawki is not None:
        _sprawdz_rodzaj_stawki(
            rodzaj_stawki,
            kst,
            data_przyjecia,
            stawka,
            stawka_amortyzacji_roczna,
            rodzaj_skladnika,
            metoda,
            samochod,
        )
    if rodzaj_skladnika == "wnip":
        _sprawdz_okres_wnip(rodzaj_wnip, stawka, data_przyjecia)
    elif uzywany:
        _sprawdz_okres_uzywanego(kst, wartosc_poczatkowa, stawka)

    wyrownac_oddanie = False
    if faktura_zakupu_id is not None:
        wyrownac_oddanie = _sprawdz_zgodnosc_z_korekta_vat(
            conn, faktura_zakupu_id, data_przyjecia, wartosc_poczatkowa
        )
        _sprawdz_roznice_w_kpir_przed_przyjeciem(conn, faktura_zakupu_id, data_przyjecia)

    odpisy_przed_programem = _sprawdz_odpisy_przed_programem(
        conn, None, wartosc_poczatkowa, odpisy_przed_programem, odpisy_przed_programem_do, data_przyjecia, metoda
    )
    if odpisy_przed_programem_zaliczone is not None:
        odpisy_przed_programem_zaliczone = _sprawdz_odpisy_zaliczone(odpisy_przed_programem_zaliczone, odpisy_przed_programem)
    with transakcja(conn):
        if wyrownac_oddanie and faktura_zakupu_id is not None:
            _wyrownaj_oddanie_do_ewidencji(conn, faktura_zakupu_id, data_przyjecia)
        cur = conn.execute(
            """
            INSERT INTO srodek_trwaly (
                nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna,
                rodzaj_skladnika, data_nabycia, sposob_nabycia, dokument_przyjecia,
                faktura_zakupu_id, metoda_amortyzacji, kategoria_samochodu, uzywany, rodzaj_wnip,
                rodzaj_stawki, potwierdzenie_placowki, samochod_osobowy,
                odpisy_przed_programem, odpisy_przed_programem_do, odpisy_przed_programem_zaliczone
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nazwa,
                kst,
                data_przyjecia.isoformat(),
                str(wartosc_poczatkowa),
                str(stawka),
                rodzaj_skladnika,
                data_nabycia.isoformat() if data_nabycia is not None else None,
                sposob_nabycia,
                dokument_przyjecia,
                faktura_zakupu_id,
                metoda,
                kategoria_samochodu,
                int(uzywany),
                rodzaj_wnip,
                rodzaj_stawki,
                1 if potwierdzam_placowke and _wymaga_potwierdzenia_placowki(kst, rodzaj_skladnika) else None,
                odpowiedz_osobowy,
                None if odpisy_przed_programem is None else str(odpisy_przed_programem),
                odpisy_przed_programem_do,
                None if odpisy_przed_programem_zaliczone is None else str(odpisy_przed_programem_zaliczone),
            ),
        )
        srodek_id = db.wymagany_lastrowid(cur)
        if odpisy_przed_programem is not None:
            # Plan z odpisami sprzed programu sprawdza limit rat; odmowa wycofuje cały zapis.
            plan_odpisow(conn, srodek_id)
        dziennik.zapisz(
            conn,
            operacja="przyjecie_srodka_trwalego",
            encja="srodek_trwaly",
            encja_id=srodek_id,
            dane_po={
                "id": srodek_id,
                "nazwa": nazwa,
                "wartosc_poczatkowa": str(wartosc_poczatkowa),
                "stawka_amortyzacji_roczna": str(stawka),
                "metoda_amortyzacji": metoda,
                "kategoria_samochodu": kategoria_samochodu,
                "samochod_osobowy": odpowiedz_osobowy,
                "uzywany": uzywany,
                "rodzaj_wnip": rodzaj_wnip,
                "kurs_euro_nbp": str(kurs_euro) if kurs_euro is not None else None,
                "rodzaj_skladnika": rodzaj_skladnika,
                "data_nabycia": data_nabycia.isoformat() if data_nabycia is not None else None,
                "sposob_nabycia": sposob_nabycia,
                "dokument_przyjecia": dokument_przyjecia,
                "faktura_zakupu_id": faktura_zakupu_id,
                "odpisy_przed_programem": None if odpisy_przed_programem is None else str(odpisy_przed_programem),
                "odpisy_przed_programem_do": odpisy_przed_programem_do,
                "odpisy_przed_programem_zaliczone": None
                if odpisy_przed_programem_zaliczone is None
                else str(odpisy_przed_programem_zaliczone),
            },
        )
    return srodek_id


def _grupa(kst: str) -> str:
    """Pierwszy znak symbolu KŚT (grupa) albo pusty napis dla symbolu bez grupy."""
    return kst.strip()[:1]


def _sprawdz_metode(metoda: str, kst: str, samochod: bool, uprawnienie_jednorazowe: bool) -> None:
    """Metoda przyspieszona tylko tam, gdzie przepis ją dopuszcza. Brak uprawnienia do
    jednorazowego odpisu program ustala od podatnika, a nie sam: art. 22k ust. 7 zależy
    od rozpoczęcia działalności albo statusu małego podatnika, których program nie zna."""
    if metoda == "liniowa":
        return
    if samochod:
        raise KpirError(
            "Samochód osobowy amortyzuje się wyłącznie metodą liniową: art. 22k ust. 1 "
            "i ust. 7 ustawy o PIT wyłączają samochody osobowe.",
            kod="kpir.metoda_niedozwolona",
        )
    if _grupa(kst) not in _GRUPY_PRZYSPIESZONE:
        raise KpirError(
            f"Metoda {metoda!r} dotyczy maszyn i urządzeń grup 3–6 i 8 oraz środków transportu "
            f"(art. 22k ust. 1 i 7), a symbol KŚT {kst!r} do nich nie należy.",
            kod="kpir.metoda_niedozwolona",
        )
    if metoda == "jednorazowa" and not uprawnienie_jednorazowe:
        raise KpirError(
            "Jednorazowy odpis (art. 22k ust. 7) wymaga potwierdzenia uprawnienia: rozpoczęcia "
            "działalności w roku odpisu albo statusu małego podatnika. Program tego nie "
            "ustala sam.",
            kod="kpir.jednorazowy_bez_uprawnienia",
        )


def najkrotszy_okres_wnip_miesiecy(rodzaj_wnip: str, na_dzien: date) -> int:
    """Najkrótszy okres odpisów od WNiP w miesiącach (art. 22m ust. 1 ustawy o PIT) dla
    rodzaju składnika. Wartości bierze rejestr reguł, z podstawą przy każdej."""
    if rodzaj_wnip not in RODZAJE_WNIP:
        raise ValueError(f"Nieznany rodzaj WNiP {rodzaj_wnip!r}.")
    return int(rejestr_regul.wartosc(RODZAJE_WNIP[rodzaj_wnip], na_dzien))


def _sprawdz_okres_wnip(rodzaj_wnip: str | None, stawka: Decimal, data_przyjecia: date) -> None:
    """Stawka WNiP nie może dać okresu krótszego niż minimum z art. 22m: stawka razy minimum
    w miesiącach nie przekracza 12 (1/okres lat). Przy WNiP rodzaj jest wymagany, więc `None`
    tu nie występuje."""
    if rodzaj_wnip is None:
        raise ValueError("Brak rodzaju WNiP do sprawdzenia okresu.")
    minimum = najkrotszy_okres_wnip_miesiecy(rodzaj_wnip, data_przyjecia)
    if stawka * minimum > Decimal("12"):
        raise KpirError(
            f"Stawka {stawka * 100:f} % daje okres amortyzacji krótszy niż {minimum} miesięcy, "
            "a tyle wynosi minimum dla tego rodzaju WNiP (art. 22m ust. 1 ustawy o PIT). "
            "Podaj niższą stawkę.",
            kod="kpir.okres_amortyzacji_za_krotki",
        )


def najkrotszy_okres_uzywanego_miesiecy(kst: str, wartosc_poczatkowa: Decimal) -> int:
    """Najkrótszy dopuszczalny okres amortyzacji używanego lub ulepszonego środka trwałego
    (art. 22j ust. 1), w miesiącach. Budynki i budowle program odrzuca: ich okresy zależą od
    rodzaju, a program go nie zna, więc nie wybiera."""
    grupa = _grupa(kst)
    if grupa == "7":
        return 30
    if grupa in ("3", "4", "5", "6", "8"):
        if wartosc_poczatkowa <= _PROG_UZYWANEGO_24M:
            return 24
        if wartosc_poczatkowa <= _PROG_UZYWANEGO_36M:
            return 36
        return 60
    raise KpirError(
        f"Używany środek o symbolu KŚT {kst!r} (budynek, budowla albo grupa 1, 2, 9): art. 22j "
        "ust. 1 pkt 3 i ust. 3 nie są w programie. Okres trzeba ustalić poza programem.",
        kod="kpir.uzywany_nieobslugiwany",
    )


def _sprawdz_okres_uzywanego(kst: str, wartosc_poczatkowa: Decimal, stawka: Decimal) -> None:
    """Stawka nie może dać okresu krótszego niż minimum z art. 22j: stawka razy minimum
    w miesiącach nie przekracza 12 (1/okres lat)."""
    minimum = najkrotszy_okres_uzywanego_miesiecy(kst, wartosc_poczatkowa)
    if stawka * minimum > Decimal("12"):
        raise KpirError(
            f"Stawka {stawka * 100:f} % daje okres amortyzacji krótszy niż {minimum} miesięcy, "
            "a tyle wynosi minimum dla używanego środka (art. 22j ust. 1). Podaj niższą stawkę.",
            kod="kpir.okres_amortyzacji_za_krotki",
        )


def udzial_limitu_samochodu(wartosc: Decimal, klucz_limitu: str, na_dzien: date) -> Decimal:
    """Część wydatku na samochód uznawana za koszt: 1 do wartości równej limitowi, a potem
    limit podzielony przez wartość (art. 23 ust. 1 pkt 4, 47 i 47a ustawy o PIT).

    Klucz limitu wskazuje wołający: dla kategorii a–c ustawy o PIT to klucze
    `SAMOCHOD_LIMIT_KAT_*`, dla ubezpieczenia `SAMOCHOD_LIMIT_UBEZPIECZENIE`. Podatek
    dochodowy od osób prawnych (B8) podaje własne klucze, bo limity CIT są zapisane
    osobno, a funkcja nie zna tego rozróżnienia."""
    if wartosc <= 0:
        raise ValueError("Wartość samochodu musi być dodatnia.")
    limit = rejestr_regul.wartosc(klucz_limitu, na_dzien)
    if wartosc <= limit:
        return Decimal("1")
    return limit / wartosc


def koszt_samochodu(
    kwota: Decimal, wartosc: Decimal, klucz_limitu: str, na_dzien: date
) -> Decimal:
    """Koszt z wydatku na samochód po limicie: kwota razy `udzial_limitu_samochodu`,
    zaokrąglona do grosza."""
    udzial = udzial_limitu_samochodu(wartosc, klucz_limitu, na_dzien)
    return (kwota * udzial).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def koszt_uzywania_samochodu_mieszany(kwota: Decimal, na_dzien: date, klucz_udzialu: str) -> Decimal:
    """Koszt używania samochodu w użytku mieszanym: 25 % wydatku nie jest kosztem, więc koszt to
    pozostałe 75 %. Klucz wskazuje wołający: PIT pkt 46a (`SAMOCHOD_UDZIAL_WYLACZONY_46A`) albo
    CIT pkt 51 (`CIT_SAMOCHOD_UDZIAL_WYLACZONY_51`)."""
    wylaczony = rejestr_regul.wartosc(klucz_udzialu, na_dzien)
    return (kwota * (Decimal("1") - wylaczony)).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def koszt_samochodu_poza_majatkiem(kwota: Decimal, na_dzien: date) -> Decimal:
    """Samochód osobowy niebędący składnikiem majątku firmy (art. 23 ust. 1 pkt 46): koszt
    używania i składki w 20 %."""
    udzial = rejestr_regul.wartosc(rejestr_regul.SAMOCHOD_UDZIAL_POZA_MAJATKIEM, na_dzien)
    return (kwota * udzial).quantize(_GROSZ, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LeasingSamochodu:
    """Opłata leasingu, najmu albo dzierżawy samochodu osobowego (art. 23 ust. 1 pkt 47a).

    `czesc_objeta_limitem`: ta część opłaty, do której odnosi się ograniczenie. Przy leasingu
    to spłata wartości samochodu z harmonogramu (ust. 5c), a program jej nie zna, więc podaje
    ją człowiek. Przy najmie i dzierżawie to cała opłata bez składek na ubezpieczenie.
    `wartosc_samochodu`: przy najmie krótszym niż 6 miesięcy to wartość przyjęta dla celów
    ubezpieczenia (ust. 5d), co też podaje człowiek.
    `kategoria`: a, b albo c, jak w pkt 4 (a: 225 000 zł także dla pojazdu elektrycznego, ust. 5e).
    Obie kwoty obejmują VAT, którego nie odlicza się (art. 23 ust. 5a), więc podaje się je z tym VAT."""

    wartosc_samochodu: Decimal
    kategoria: str
    czesc_objeta_limitem: Decimal


def koszt_leasingu_samochodu(
    kwota: Decimal,
    leasing: LeasingSamochodu,
    na_dzien: date,
    klucze_kategorii: Mapping[str, str],
) -> Decimal:
    """Koszt opłaty po ograniczeniu z art. 23 ust. 1 pkt 47a (PIT) albo pkt 49a (CIT): część
    objęta limitem razy (1 − udział limitu) nie wchodzi do kosztu. Udział liczy
    `udzial_limitu_samochodu`, tak jak odpis z pkt 4, więc limit to 225 000, 150 000 albo
    100 000 zł zależnie od kategorii. `klucze_kategorii` mapuje a, b, c na klucze rejestru
    danego podatku (PIT: `KATEGORIE_SAMOCHODU`, CIT: `podatki.cit.KLUCZE_LIMITU_CIT`)."""
    if leasing.kategoria not in klucze_kategorii:
        raise ValueError(
            f"Nieznana kategoria samochodu {leasing.kategoria!r}. Dozwolone: "
            f"{', '.join(klucze_kategorii)}."
        )
    if not (Decimal("0") <= leasing.czesc_objeta_limitem <= kwota):
        raise ValueError(
            f"Część objęta limitem ({leasing.czesc_objeta_limitem} zł) musi mieścić się w koszcie "
            f"opłaty ({kwota} zł) i nie może być ujemna."
        )
    udzial = udzial_limitu_samochodu(
        leasing.wartosc_samochodu, klucze_kategorii[leasing.kategoria], na_dzien
    )
    poza_kosztem = (leasing.czesc_objeta_limitem * (Decimal("1") - udzial)).quantize(
        _GROSZ, rounding=ROUND_HALF_UP
    )
    return kwota - poza_kosztem


#: Rodzaje zakupu z samochodem osobowym, którego koszt liczy ograniczenie z art. 23 ust. 1 pkt 46, 46a i 47 PIT.
RODZAJE_SAMOCHODU_ZAKUPU = ("ubezpieczenie", "uzywanie_mieszane", "poza_majatkiem")

#: Zakup, którego limit z art. 23 ust. 1 pkt 46, 46a i 47 nie dotyczy (np. nie jest samochodem osobowym). Wybrany wprost,
#: więc odróżnia się od braku wyboru, który przy podstawie pojazd_86a program odmawia.
RODZAJ_BEZ_LIMITU = kpir_model.SAMOCHOD_BEZ_LIMITU


@dataclass(frozen=True)
class SamochodZakupu:
    """Zakup związany z samochodem osobowym, w którym program liczy koszt po ograniczeniu.

    `ubezpieczenie`: składka na ubezpieczenie samochodu (pkt 47), koszt tylko w części do 150 000 zł wartości
    samochodu przyjętej dla celów ubezpieczenia. `wartosc_ubezpieczenia` podaje człowiek, program jej nie zgaduje.
    `uzywanie_mieszane`: koszt używania samochodu, który służy też celom niezwiązanym z firmą (pkt 46a), 25 % nie
    jest kosztem. `poza_majatkiem`: samochód niebędący składnikiem majątku firmy, koszty używania i składki w 20 % (pkt 46).
    """

    rodzaj: str
    wartosc_ubezpieczenia: Decimal | None = None


def koszt_samochodu_zakupu(kwota: Decimal, samochod: SamochodZakupu, na_dzien: date) -> Decimal:
    """Koszt zakupu po ograniczeniu z art. 23 ust. 1 pkt 46, 46a albo 47 PIT, zależnie od rodzaju."""
    if samochod.rodzaj == "ubezpieczenie":
        if samochod.wartosc_ubezpieczenia is None:
            raise ValueError("Składka z limitem wymaga wartości samochodu przyjętej dla celów ubezpieczenia.")
        return koszt_samochodu(
            kwota, samochod.wartosc_ubezpieczenia, rejestr_regul.SAMOCHOD_LIMIT_UBEZPIECZENIE, na_dzien
        )
    if samochod.rodzaj == "uzywanie_mieszane":
        return koszt_uzywania_samochodu_mieszany(kwota, na_dzien, rejestr_regul.SAMOCHOD_UDZIAL_WYLACZONY_46A)
    if samochod.rodzaj == "poza_majatkiem":
        return koszt_samochodu_poza_majatkiem(kwota, na_dzien)
    raise ValueError(
        f"Nieznany rodzaj zakupu samochodu {samochod.rodzaj!r}. Dozwolone: {', '.join(RODZAJE_SAMOCHODU_ZAKUPU)}."
    )


def _sprawdz_wspolczynnik_degresywny(data_przyjecia: date) -> None:
    """Współczynnik degresywny z art. 22k ust. 1 (rejestr: 2,0 od 1.01.2026) musi istnieć dla roku
    pierwszego odpisu. Bez niego plan rzuca `podatki.brak_reguly`, a składnik już zapisany psuje
    listę wszystkich środków, więc odmowa idzie przed INSERT-em. Program nie zgaduje współczynnika."""
    rok = int(miesiac_pierwszego_odpisu(data_przyjecia)[:4])
    klucz = rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK
    try:
        rejestr_regul.wartosc(klucz, date(rok, 1, 1))
    except PodatkiError as blad:
        raise KpirError(
            f"Odpis degresywny za {rok} rok wymaga współczynnika z art. 22k ust. 1 ustawy o PIT, "
            f"a program zna go od {rejestr_regul.poczatek(klucz).isoformat()}, więc za ten rok nie zgaduje go. "
            "Przy tej dacie przyjęcia wybierz metodę liniową.",
            kod="kpir.degresywna_brak_wspolczynnika",
        ) from blad


def _sprawdz_limit_jednorazowy(
    conn: sqlite3.Connection,
    rok: int,
    wartosc: Decimal,
    kurs_euro: Decimal | None,
) -> None:
    """Limit jednorazowych odpisów z art. 22k ust. 7: w roku przyjęcia suma wartości początkowych
    środków z odpisem jednorazowym nie przekracza 50 000 euro przeliczonych na złote kursem z
    art. 22k ust. 12 (`przelicz_euro`, zaokrąglenie do 1000 zł). Wartości do progu z ust. 9 (10 000 zł)
    do limitu nie wchodzą."""
    if kurs_euro is None:
        raise KpirError(
            "Jednorazowy odpis (art. 22k ust. 7) wymaga kursu euro z art. 22k ust. 12, a go nie podano.",
            kod="kpir.limit_euro_brak_kursu",
        )
    na_rok = date(rok, 1, 1)
    limit_euro = rejestr_regul.wartosc(rejestr_regul.AMORT_JEDNORAZOWY_LIMIT_EURO, na_rok)
    limit_zl = kursy_nbp.przelicz_euro(limit_euro, kurs_euro)
    prog = rejestr_regul.wartosc(rejestr_regul.AMORT_JEDNORAZOWY_PROG_ZL, na_rok)
    wartosci = [wartosc]
    wartosci.extend(
        Decimal(wiersz[0])
        for wiersz in conn.execute(
            "SELECT wartosc_poczatkowa FROM srodek_trwaly "
            "WHERE metoda_amortyzacji = 'jednorazowa' AND substr(data_przyjecia, 1, 4) = ?",
            (str(rok),),
        )
    )
    suma = sum((w for w in wartosci if w > prog), Decimal("0"))
    if suma > limit_zl:
        raise KpirError(
            f"Jednorazowe odpisy w roku {rok} wyniosłyby {suma} zł, a limit to {limit_zl} zł "
            f"({limit_euro} euro przy kursie {kurs_euro}, art. 22k ust. 7 i 12 ustawy o PIT).",
            kod="kpir.limit_jednorazowy_przekroczony",
        )


def wymagaj_kategorii_samochodu(
    nazwa: str,
    wartosc: Decimal,
    data_przyjecia: date,
    na_dzien: date,
    *,
    srodek_trwaly_id: int | None,
    kst: str | None = None,
    miesiace_w_pelnej_kwocie: tuple[str, ...] = (),
) -> None:
    """Samochód osobowy droższy niż najniższy limit musi mieć kategorię, bo od niej zależy koszt.

    Najniższy limit zależy od daty wprowadzenia: przed 1.01.2026 lit. c ma 150 000 zł, więc
    najniższy to 150 000 zł, a nie 100 000 zł.

    Odmowa podaje polecenie, którym kategorię dopisuje się do środka: przy przyjęciu (`srodek_trwaly_id`
    jest `None`) flagę przyjęcia, a przy odpisie `srodki-trwale uzupelnij` dla tego środka i roku odpisu."""
    najnizszy = rejestr_regul.wartosc(klucz_limitu_kategorii("c", data_przyjecia), na_dzien)
    if wartosc > najnizszy:
        elektryczny = kst is not None and kst_slownik.symbol_wykazu(kst).startswith(
            kst_slownik.SYMBOL_SAMOCHOD_ELEKTRYCZNY
        )
        if srodek_trwaly_id is None:
            podaj = "Podaj kategorię samochodu przy przyjęciu: `srodki-trwale przyjmij --kategoria-samochodu <a|b|c>`."
        elif elektryczny:
            # KST 745 bez odpowiedzi: „nie_osobowy” to też odpowiedź, a nie tylko brak kategorii.
            podaj = (
                "Podaj, czy samochód jest osobowy: `srodki-trwale uzupelnij --id "
                f"{srodek_trwaly_id} --kategoria-samochodu <a|b|c|nie_osobowy> --rok-eksportu {na_dzien.year}`, "
                "gdzie a, b albo c to kategoria osobowego, a nie_osobowy to odpowiedź „to nie samochód osobowy”."
            )
        else:
            podaj = (
                "Podaj kategorię samochodu: `srodki-trwale uzupelnij --id "
                f"{srodek_trwaly_id} --kategoria-samochodu <a|b|c> --rok-eksportu {na_dzien.year}`."
            )
        if srodek_trwaly_id is not None:
            podaj += (
                " W oknie: przycisk „Uzupełnij metadane JPK_ST…” na ekranie Środki trwałe. "
                "Na stronie: sekcja „Metadane JPK_ST”, pole o samochód osobowy."
            )
        if miesiace_w_pelnej_kwocie:
            podaj += (
                f" Odpisy już zaksięgowane w pełnej kwocie, bez odpowiedzi: {', '.join(miesiace_w_pelnej_kwocie)}. "
                "Za te miesiące koszt mógł być za wysoki; program ich nie przelicza."
            )
        raise KpirError(
            f"Samochód {nazwa!r} kosztuje {wartosc} zł, ponad {najnizszy} zł. "
            f"Odpis wymaga kategorii z art. 23 ust. 1 pkt 4 lit. a–c{' albo odpowiedzi, czy to samochód osobowy' if elektryczny else ''}. {podaj}",
            kod="kpir.samochod_bez_kategorii",
        )


def _koszt_odpisu(
    srodek: sqlite3.Row, kwota: Decimal, miesiac: str, miesiace_w_pelnej_kwocie: tuple[str, ...]
) -> Decimal:
    """Koszt odpisu w KPiR. Odpis w ewidencji zostaje pełny; z samochodu osobowego do KPiR
    idzie część w limicie (art. 23 ust. 1 pkt 4). Bez kategorii przy wartości powyżej
    najniższego limitu odpisu nie ma, bo nie wiadomo, który limit obowiązuje. KST 745 bez odpowiedzi
    (`samochod_osobowy` NULL) to ten sam przypadek: NULL nie jest odpowiedzią „nieosobowy”, więc odpis
    powyżej najniższego limitu odmawia. `miesiace_w_pelnej_kwocie` to odpisy już zaksięgowane bez odpowiedzi."""
    osobowy = kst_slownik.odpowiedz_samochod_osobowy(
        srodek["kst"], srodek["kategoria_samochodu"], srodek["samochod_osobowy"]
    )
    if osobowy is False:
        return kwota
    wartosc = Decimal(srodek["wartosc_poczatkowa"])
    kategoria = srodek["kategoria_samochodu"]
    na_dzien = date.fromisoformat(f"{miesiac}-01")
    data_przyjecia = date.fromisoformat(srodek["data_przyjecia"])
    if osobowy is None or kategoria is None:
        # Poniżej najniższego limitu każda odpowiedź daje pełny koszt, więc odmowa jest tylko powyżej niego.
        wymagaj_kategorii_samochodu(
            srodek["nazwa"],
            wartosc,
            data_przyjecia,
            na_dzien,
            srodek_trwaly_id=srodek["id"],
            kst=srodek["kst"],
            miesiace_w_pelnej_kwocie=miesiace_w_pelnej_kwocie,
        )
        return kwota
    klucz = klucz_limitu_kategorii(kategoria, data_przyjecia)
    return koszt_samochodu(kwota, wartosc, klucz, na_dzien)


# --- rozkłady odpisów (art. 22h, 22i, 22k) ---


def uzupelnij_dane_jpk_st(
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    rodzaj_skladnika: str | None = None,
    data_nabycia: date | None = None,
    sposob_nabycia: str | None = None,
    dokument_przyjecia: str | None = None,
    wydatki_nabycia: Decimal | None = None,
    kategoria_samochodu: str | None = None,
    potwierdzam_placowke: bool = False,
    odpisy_przed_programem: Decimal | None = None,
    odpisy_przed_programem_do: str | None = None,
    odpisy_przed_programem_zaliczone: Decimal | None = None,
) -> tuple[str, ...]:
    """Uzupełnia dane kartoteki dla środka już przyjętego: dane wymagane przez
    `JPK_ST(1)` (środki przyjęte przed migracją 0022 mają je puste, bo ewidencja ich
    wtedy nie zbierała) i wydatki na nabycie (migracja 0309), których wykaz wymaga.

    Zmienia WYŁĄCZNIE te pola, które podano; `None` znaczy „nie ruszaj”,
    nie „wyczyść”. Nie da się tym poleceniem zmienić wartości
    początkowej, stawki ani daty przyjęcia — to są dane, na których
    stoją już zaksięgowane odpisy, a ich cicha zmiana rozjechałaby
    księgę z ewidencją. Wydatki na nabycie nie są wartścią początkową: `0`
    znaczy „nic nie wydano” (darowizna), a brak wpisu wykaz odmawia.

    `potwierdzam_placowke` zapisuje potwierdzenie placówki dla KST 110 (migracja 0351). Bez niego
    odpis tego składnika jest odmową. Dla innego symbolu i dla WNiP program odmawia, bo potwierdzenie
    nie ma tam znaczenia, a zapisany znacznik zmyliłby odczyt.

    `kategoria_samochodu`: lit. a, b albo c dla samochodu osobowego przyjętego bez kategorii (wpisy z 0.1.0).
    Ta sama reguła zgodności co przy przyjęciu: KST 741 albo 745. Zapisanej kategorii program nie zmienia, bo od
    niej zależą odpisy już w księdze; ta sama wartość przechodzi bez błędu. Dla KST 745 bez kategorii, z odpisami
    już zaksięgowanymi jako nieosobowe, dopisanie kategorii jest odmową, bo zmieniłoby ich koszt.

    Każda zmiana idzie do dziennika ze stanem PRZED i PO: uzupełnienie
    danych deklaracji po fakcie musi zostawiać ślad, kto i kiedy je
    wpisał."""
    _waliduj_dane_jpk_st(rodzaj_skladnika, sposob_nabycia)
    if rodzaj_skladnika == "wnip":
        # WNiP ma okres z art. 22m i stawkę podaną wprost, a te sprawdza tylko przyjęcie. Uzupełnienie
        # ustawiłoby rodzaj bez tej kontroli, więc program go nie przyjmuje.
        raise KpirError(
            "WNiP podaje się przy przyjęciu środka, z rodzajem, okresem i stawką (art. 22m ustawy o PIT). "
            "Uzupełnienie go nie sprawdza okresu ani metody, więc program tego nie przyjmuje.",
            kod="kpir.wnip_tylko_przy_przyjeciu",
        )
    if wydatki_nabycia is not None and wydatki_nabycia < 0:
        raise ValueError("Wydatki na nabycie nie mogą być ujemne.")

    zmiany: dict[str, str | int | None] = {}
    if rodzaj_skladnika is not None:
        zmiany["rodzaj_skladnika"] = rodzaj_skladnika
    if data_nabycia is not None:
        zmiany["data_nabycia"] = data_nabycia.isoformat()
    if sposob_nabycia is not None:
        zmiany["sposob_nabycia"] = sposob_nabycia
    if dokument_przyjecia is not None:
        zmiany["dokument_przyjecia"] = dokument_przyjecia
    if wydatki_nabycia is not None:
        zmiany["wydatki_nabycia"] = str(wydatki_nabycia)
    if kategoria_samochodu == SAMOCHOD_NIEOSOBOWY:
        zmiany["samochod_osobowy"] = 0
    elif kategoria_samochodu is not None:
        zmiany["kategoria_samochodu"] = kategoria_samochodu
        zmiany["samochod_osobowy"] = 1
    if potwierdzam_placowke:
        zmiany["potwierdzenie_placowki"] = 1
    if odpisy_przed_programem is not None:
        zmiany["odpisy_przed_programem"] = str(odpisy_przed_programem)
    if odpisy_przed_programem_do is not None:
        zmiany["odpisy_przed_programem_do"] = odpisy_przed_programem_do
    if not zmiany:
        raise ValueError("Nie podano żadnej danej do uzupełnienia.")

    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        przed = conn.execute(
            "SELECT kst, stawka_amortyzacji_roczna, rodzaj_skladnika, data_nabycia, sposob_nabycia, "
            "dokument_przyjecia, wydatki_nabycia, potwierdzenie_placowki, kategoria_samochodu, samochod_osobowy, "
            "wartosc_poczatkowa, data_przyjecia, odpisy_przed_programem, odpisy_przed_programem_do, data_zbycia, "
            "odpisy_przed_programem_zaliczone, metoda_amortyzacji, stawka_amortyzacji_roczna "
            "FROM srodek_trwaly WHERE id = ?",
            (srodek_trwaly_id,),
        ).fetchone()
        if przed is None:
            raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")
        if odpisy_przed_programem is not None or odpisy_przed_programem_do is not None:
            if przed["data_zbycia"] is not None:
                raise KpirError(
                    "Składnik jest zbyty, więc odpisów sprzed programu nie zmienia się po zbyciu: wartość "
                    "niezamortyzowana i koszt zbycia już z nich policzono.",
                    kod="kpir.odpisy_przed_po_zbyciu",
                )
            zapisana_kwota = przed["odpisy_przed_programem"]
            zapisany_miesiac = przed["odpisy_przed_programem_do"]
            kwota_efektywna = (
                odpisy_przed_programem
                if odpisy_przed_programem is not None
                else (None if zapisana_kwota is None else Decimal(zapisana_kwota))
            )
            miesiac_efektywny = odpisy_przed_programem_do if odpisy_przed_programem_do is not None else zapisany_miesiac
            # Poprawka wartości jest dozwolona, dopóki składnik nie jest zbyty: zmiana idzie do dziennika ze stanem przed.
            # Odpisy zaksięgowane w objętych miesiącach blokuje sprawdzenie, a granice i zakres ma ta sama walidacja.
            kwota_zapisywana = _sprawdz_odpisy_przed_programem(
                conn, srodek_trwaly_id, Decimal(przed["wartosc_poczatkowa"]), kwota_efektywna, miesiac_efektywny,
                date.fromisoformat(przed["data_przyjecia"]), przed["metoda_amortyzacji"],
            )
            if odpisy_przed_programem is not None:
                zmiany["odpisy_przed_programem"] = str(kwota_zapisywana)
        if odpisy_przed_programem_zaliczone is not None:
            zaliczone = _sprawdz_odpisy_zaliczone(
                odpisy_przed_programem_zaliczone, kwota_efektywna_zaliczonych(przed, odpisy_przed_programem)
            )
            zmiany["odpisy_przed_programem_zaliczone"] = str(zaliczone)
        if kategoria_samochodu == SAMOCHOD_NIEOSOBOWY:
            if not kst_slownik.symbol_wykazu(przed["kst"]).startswith(kst_slownik.SYMBOL_SAMOCHOD_ELEKTRYCZNY):
                raise NieprawidloweDaneError(
                    f"Odpowiedź „{SAMOCHOD_NIEOSOBOWY}” dotyczy wyłącznie KŚT 745 (samochód elektryczny), "
                    f"a składnik ma KŚT {przed['kst']!r}.",
                    kod="kpir.kategoria_nie_samochod_osobowy",
                )
            if przed["samochod_osobowy"] == 1:
                raise KpirError(
                    "Składnik jest już oznaczony jako samochód osobowy, więc nie można ustawić „nie_osobowy”. "
                    "Od tej odpowiedzi zależy limit odpisów, więc program jej nie zmienia.",
                    kod="kpir.kategoria_samochodu_ustalona",
                )
        elif kategoria_samochodu is not None:
            _sprawdz_kategorie_samochodu(przed["kst"], kategoria_samochodu)
            zapisana = przed["kategoria_samochodu"]
            if zapisana is not None and zapisana != kategoria_samochodu:
                raise KpirError(
                    f"Składnik ma już kategorię {zapisana!r}, a podano {kategoria_samochodu!r}. Od kategorii zależą "
                    "odpisy, które mogły wejść do księgi, więc program jej nie zmienia.",
                    kod="kpir.kategoria_samochodu_ustalona",
                )
            if przed["samochod_osobowy"] == 0:
                odpisy = conn.execute(
                    "SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? LIMIT 1", (srodek_trwaly_id,)
                ).fetchone()
                if odpisy is not None:
                    raise KpirError(
                        "Składnik zapisany jako samochód nieosobowy (KŚT 745 bez kategorii) ma już odpisy zaksięgowane "
                        "jako nieosobowe. Dopisanie kategorii zmieniłoby ich koszt, a program ich nie przelicza.",
                        kod="kpir.kategoria_po_odpisach_nieosobowego",
                    )
        if potwierdzam_placowke:
            if not _wymaga_potwierdzenia_placowki(przed["kst"], przed["rodzaj_skladnika"]):
                raise KpirError(
                    f"Potwierdzenie placówki dotyczy wyłącznie KŚT 110 (nie WNiP), a środek ma KŚT {przed['kst']!r}.",
                    kod="kpir.placowka_nie_110",
                )
            _sprawdz_potwierdzenie_placowki(
                przed["kst"], przed["rodzaj_skladnika"], True, Decimal(przed["stawka_amortyzacji_roczna"])
            )
        if rodzaj_skladnika is not None and przed["rodzaj_skladnika"] not in (None, rodzaj_skladnika):
            # Od rodzaju zależy okres i zasady odpisów, a odpisy mogły już wejść do księgi.
            raise KpirError(
                f"Rodzaju składnika nie zmienia się po przyjęciu: jest ustawiony „{przed['rodzaj_skladnika']}”.",
                kod="kpir.rodzaj_skladnika_ustalony",
            )

        # Odpowiedź z NULL przechodzi w 0 albo 1: odpisy zaksięgowane przed nią poszły w pełnej kwocie. Program ich nie
        # przelicza, więc ich miesiące idą do dziennika jako lista do sprawdzenia. Lista powstaje tylko przy odpowiedzi
        # „osobowy”: przy „nieosobowy” pełna kwota jest poprawna, a przy wartości w limicie też.
        # Warunek patrzy na kategorię, nie na `samochod_osobowy`: KŚT 741 z wersji 0.1.0 ma `samochod_osobowy = 1` z migracji
        # 0485, a odpisy poszły w pełnej kwocie, bo kategorii nie było.
        odpisy_w_pelnej_kwocie = (
            _miesiace_odpisow_ponad_limit(conn, srodek_trwaly_id, przed, kategoria_samochodu)
            if kategoria_samochodu is not None and przed["kategoria_samochodu"] is None and zmiany.get("samochod_osobowy") == 1
            else ()
        )
        ustawienia = ", ".join(f"{kolumna} = ?" for kolumna in zmiany)
        conn.execute(
            f"UPDATE srodek_trwaly SET {ustawienia} WHERE id = ?",
            (*zmiany.values(), srodek_trwaly_id),
        )
        if "odpisy_przed_programem" in zmiany or "odpisy_przed_programem_do" in zmiany:
            # Nowy plan musi zmieścić się w limicie rat; odmowa wycofuje poprawkę razem z dziennikiem.
            plan_odpisow(conn, srodek_trwaly_id)
        dziennik.zapisz(
            conn,
            operacja="uzupelnienie_danych_jpk_st",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={
                "id": srodek_trwaly_id,
                **{kolumna: przed[kolumna] for kolumna in zmiany},
            },
            dane_po={
                "id": srodek_trwaly_id,
                **zmiany,
                **({"odpisy_w_pelnej_kwocie": list(odpisy_w_pelnej_kwocie)} if odpisy_w_pelnej_kwocie else {}),
            },
        )
    return odpisy_w_pelnej_kwocie


def odpis_miesieczny(
    wartosc_poczatkowa: Decimal, stawka_amortyzacji_roczna: Decimal
) -> Decimal:
    """Amortyzacja liniowa: odpis roczny = wartość początkowa * stawka
    roczna; odpis miesięczny = odpis roczny / 12, zaokrąglony do pełnych
    groszy (ROUND_HALF_UP)."""
    odpis_roczny = wartosc_poczatkowa * stawka_amortyzacji_roczna
    return (odpis_roczny / Decimal("12")).quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _miesiace_odpisow_w_pelnej_kwocie(conn: sqlite3.Connection, srodek_trwaly_id: int) -> tuple[str, ...]:
    """Miesiące już zaksięgowanych odpisów składnika, rosnąco. Gdy odpowiedzi o samochód osobowy nie było,
    każdy z nich poszedł do KPiR w pełnej kwocie, więc to lista miesięcy, za które koszt mógł być za wysoki."""
    return tuple(
        str(w[0])
        for w in conn.execute(
            "SELECT miesiac FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? ORDER BY miesiac",
            (srodek_trwaly_id,),
        ).fetchall()
    )


def _miesiace_odpisow_ponad_limit(
    conn: sqlite3.Connection, srodek_trwaly_id: int, przed: sqlite3.Row, kategoria: str
) -> tuple[str, ...]:
    """Miesiące odpisów, których pełna kwota przekracza limit wybranej kategorii a–c dla daty wprowadzenia. Miesiące
    bez reguły tej kategorii trafiają na listę zawsze, bo nie wiadomo, czy limit przekroczono. Wartość równa limitowi albo
    niżej daje pełny koszt, więc nie idzie na listę."""
    wartosc = Decimal(str(przed["wartosc_poczatkowa"]))
    klucz = klucz_limitu_kategorii(kategoria, date.fromisoformat(przed["data_przyjecia"]))
    miesiace: list[str] = []
    for miesiac in _miesiace_odpisow_w_pelnej_kwocie(conn, srodek_trwaly_id):
        rok, numer = int(miesiac[:4]), int(miesiac[5:7])
        dzien = date(rok, numer, calendar.monthrange(rok, numer)[1])
        if not rejestr_regul.obowiazuje_klucz(klucz, dzien) or wartosc > rejestr_regul.wartosc(klucz, dzien):
            miesiace.append(miesiac)
    return tuple(miesiace)


def odpis_po_zbyciu_w_koszcie(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiac: str) -> bool:
    """Czy rata za `miesiac` jest już w koszcie zbycia. Tak tylko wtedy, gdy zbycie zaksięgowało wartość niezamortyzowaną
    w kosztach (wpis zbycia z kol. 15 większym od zera) i rata leży w miesiącach do zbycia włącznie. Zbycie bez kosztu
    (kradzież, niedobór, cele osobiste, likwidacja przez zmianę działalności) koszt zbycia zostawia zerem, więc rata do
    miesiąca zbycia wolno jeszcze zaksięgować po otwarciu miesiąca i nie jest to błąd."""
    wiersz = conn.execute(
        "SELECT s.data_zbycia, w.kol15_pozostale_wydatki FROM srodek_trwaly s "
        "LEFT JOIN kpir_wpis w ON w.id = s.kpir_wpis_zbycia_id WHERE s.id = ?",
        (srodek_trwaly_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] is None or miesiac > str(wiersz[0])[:7]:
        return False
    return wiersz[1] is not None and Decimal(wiersz[1]) > 0


def zaksieguj_odpis(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiac: str) -> int:
    """Księguje odpis amortyzacyjny za `miesiac` ('YYYY-MM') do KPIR
    kol. 15 (pozostałe wydatki). Wymaga remanentu roku i otwartego
    miesiąca — te same reguły co pozostałe wpisy KPIR."""
    # Kontrola duplikatu odpisu, remanent i otwartość miesiąca czytają stan
    # bazy — poza transakcją dwa równoległe wywołania dla tego samego
    # środka i miesiąca przeszłyby kontrolę duplikatu jednocześnie.
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        srodek = conn.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
        ).fetchone()
        if srodek is None:
            raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")
        if kst_nieamortyzowany(srodek["kst"]):
            raise KpirError(_komunikat_nieamortyzowany(srodek["kst"]), kod="kpir.kst_nieamortyzowany")
        if brak_potwierdzenia_placowki(srodek["kst"], srodek["rodzaj_skladnika"], srodek["potwierdzenie_placowki"]):
            raise KpirError(
                _komunikat_brak_potwierdzenia_placowki(srodek_trwaly_id, srodek["kst"]),
                kod="kpir.placowka_bez_potwierdzenia",
            )

        pierwszy_dzien = date(int(miesiac[:4]), int(miesiac[5:7]), 1)
        if podatki_profil.odpis_zawieszony(conn, pierwszy_dzien):
            raise KpirError(
                f"Za {miesiac} nie ma odpisu amortyzacyjnego: działalność jest zawieszona "
                "od wcześniejszego miesiąca, a składniki nieużywane na skutek zawieszenia "
                "nie podlegają amortyzacji (art. 22c pkt 5 ustawy o podatku dochodowym).",
                kod="kpir.odpis_zawieszenie")

        istniejacy = conn.execute(
            "SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = ?",
            (srodek_trwaly_id, miesiac),
        ).fetchone()
        if istniejacy:
            raise KpirError(
                f"Odpis za {miesiac} dla środka trwałego id={srodek_trwaly_id} "
                "już istnieje.", kod="kpir.odpis_juz_istnieje")
        if odpis_po_zbyciu_w_koszcie(conn, srodek_trwaly_id, miesiac):
            zbyto = str(srodek["data_zbycia"])[:10]
            raise KpirError(
                f"Za {miesiac} odpis nie wróci do księgi: środek zbyto {zbyto}, a jego wartość niezamortyzowana "
                "(koszt zbycia) już obejmuje ten miesiąc. Drugi odpis zawyżyłby koszty.",
                kod="kpir.odpis_po_zbyciu_w_koszcie")

        # Kwota bierze się Z PLANU, nie z samej stawki. Rata liczona wprost
        # ze stawki jest równa dla wszystkich miesięcy, a ostatnia ma być
        # RESZTĄ — inaczej suma odpisów przebija wartość początkową, czego
        # art. 22h ust. 1 pkt 1 nie dopuszcza („do końca tego miesiąca, w
        # którym następuje zrównanie sumy odpisów z wartością początkową").
        # Plan pilnuje też obu granic okresu: pierwszej raty miesiąc po
        # przyjęciu i ostatniej raty w miesiącu zbycia składnika.
        #
        # Ta kontrola idzie PRZED remanentem i otwartością miesiąca
        # świadomie: „ten miesiąc w ogóle nie ma raty" jest odmową
        # mocniejszą i bardziej pomocną niż „brak remanentu za 2031 rok".
        plan = plan_odpisow(conn, srodek_trwaly_id)
        pozycja_planu = next((p for p in plan if p.miesiac == miesiac), None)
        if pozycja_planu is None:
            zakres = (
                f"{plan[0].miesiac} – {plan[-1].miesiac}"
                if plan
                else "brak (składnik nie ma ani jednej raty)"
            )
            raise KpirError(
                f"Miesiąc {miesiac} leży poza planem amortyzacji składnika "
                f"id={srodek_trwaly_id}. Plan obejmuje: {zakres}.", kod="kpir.odpis_poza_planem")
        kwota = pozycja_planu.kwota
        koszt = _koszt_odpisu(srodek, kwota, miesiac, _miesiace_odpisow_w_pelnej_kwocie(conn, srodek_trwaly_id))
        opis = f"Odpis amortyzacyjny — {srodek['nazwa']}"
        if koszt != kwota:
            opis += (
                f" (limit art. 23 ust. 1 pkt 4: koszt {koszt} zł z odpisu {kwota} zł)"
            )

        rok = int(miesiac[:4])
        kpir_model.wymagaj_remanent(conn, rok)
        kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)

        lp = kpir_model._nastepny_lp(conn, rok)
        zero = str(Decimal("0"))
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'odpis_amortyzacyjny', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                date.fromisoformat(f"{miesiac}-01").isoformat(),
                opis,
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                str(koszt),
                str(koszt),
                zero,
                srodek_trwaly_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        conn.execute(
            """
            INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id)
            VALUES (?, ?, ?, ?)
            """,
            (srodek_trwaly_id, miesiac, str(kwota), wpis_id),
        )
        dziennik.zapisz(
            conn,
            operacja="odpis_amortyzacyjny",
            encja="kpir_wpis",
            dane_po={
                "kpir_wpis_id": wpis_id,
                "srodek_trwaly_id": srodek_trwaly_id,
                "miesiac": miesiac,
                "kwota": str(kwota),
            },
        )
    return wpis_id


def stornuj_odpis(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiac: str) -> int:
    """Storno odpisu KPiR za `miesiac`: wpis ujemny w kol. 15 i 16 za ten sam miesiąc, na kwotę wpisu
    pierwotnego, oraz usunięcie wiersza `odpis_amortyzacyjny`. Wpis pierwotny zostaje w dzienniku, bo KPiR
    się nie kasuje; storno go równoważy, więc suma kosztów wobec odpisu niezaksięgowanego się nie zmienia.
    Usunięcie wiersza zwalnia miesiąc w planie i zdejmuje blokadę zbycia (`zbadz_skladnik`).
    Wymaga remanentu i otwartego miesiąca, tak jak zapis odpisu."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        odpis = conn.execute(
            "SELECT id, kwota, kpir_wpis_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = ?",
            (srodek_trwaly_id, miesiac),
        ).fetchone()
        if odpis is None or odpis["kpir_wpis_id"] is None:
            raise KpirError(
                f"Za {miesiac} nie ma odpisu KPiR dla środka id={srodek_trwaly_id}, więc nie ma czego stornować.",
                kod="kpir.odpis_brak_do_storna",
            )
        pierwotny = conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (odpis["kpir_wpis_id"],)
        ).fetchone()
        srodek = conn.execute(
            "SELECT nazwa, data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
        ).fetchone()
        if srodek["data_zbycia"]:
            # Koszt zbycia (wartość niezamortyzowana) został policzony z tym odpisem, a ewidencja nie cofa zbycia,
            # więc storno zmieniłoby koszt bez śladu w zbyciu.
            raise KpirError(
                f"Składnik id={srodek_trwaly_id} jest zbyty ({srodek['data_zbycia']}), więc odpisu za {miesiac} "
                "nie stornuje się: zbycie policzyło z nim wartość niezamortyzowaną (art. 23 ust. 1 pkt 1 ustawy "
                "o PIT), a program nie cofa zbycia. Odpis zostaje w KPiR. Jeśli jest błędny, błąd poprawiasz "
                "poza programem w rozliczeniu roku zbycia; zbycia programem nie zmieniasz.",
                kod="kpir.storno_zbytego_skladnika",
            )
        rok = int(miesiac[:4])
        kpir_model.wymagaj_remanent(conn, rok)
        kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)
        koszt = Decimal(pierwotny["kol15_pozostale_wydatki"])
        lp = kpir_model._nastepny_lp(conn, rok)
        zero = str(Decimal("0"))
        minus_koszt = str(-koszt)
        cur = conn.execute(
            """
            INSERT INTO kpir_wpis (
                rok, lp, miesiac, data_zdarzenia, kol8_opis,
                kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                kol11_razem_przychod, kol12_zakup_towarow,
                kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                zrodlo_typ, zrodlo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'odpis_amortyzacyjny', ?)
            """,
            (
                rok,
                lp,
                miesiac,
                date.fromisoformat(f"{miesiac}-01").isoformat(),
                f"Storno odpisu amortyzacyjnego — {srodek['nazwa']}",
                zero,
                zero,
                zero,
                zero,
                zero,
                zero,
                minus_koszt,
                minus_koszt,
                zero,
                srodek_trwaly_id,
            ),
        )
        wpis_id = db.wymagany_lastrowid(cur)
        conn.execute("DELETE FROM odpis_amortyzacyjny WHERE id = ?", (odpis["id"],))
        dziennik.zapisz(
            conn,
            operacja="odpis_amortyzacyjny_storno",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={
                "kpir_wpis_id": odpis["kpir_wpis_id"],
                "srodek_trwaly_id": srodek_trwaly_id,
                "miesiac": miesiac,
                "kwota": str(odpis["kwota"]),
            },
            dane_po={
                "kpir_wpis_id": wpis_id,
                "srodek_trwaly_id": srodek_trwaly_id,
                "miesiac": miesiac,
                "kwota": minus_koszt,
            },
        )
    return wpis_id


#: Słownik `TWykreslenie` ze schemy `JPK_ST(1)` (G_19) — kody i ich
#: znaczenie. Kody schemy, nie własne nazwy, z tego samego powodu co
#: `SPOSOBY_NABYCIA` wyżej: to jest pytanie zadawane przy ZBYCIU
#: składnika, a nie przy generowaniu pliku rok później. Własny słownik
#: („likwidacja", „wycofanie na cele osobiste") wyglądałby bogaciej, ale
#: nie mapowałby się na schemę i przy generowaniu JPK_ST trzeba by
#: zgadywać.
#:
#: Od przyczyny zależy też los wartości niezamortyzowanej — patrz
#: `zbadz_skladnik`.
PRZYCZYNY_ZBYCIA = {
    "S": "sprzedaż (odpłatne zbycie)",
    "X": "stwierdzenie niedoboru",
    "K": "kradzież",
    "D": "darowizna",
    "N": "wkład niepieniężny",
    "I": "inne (w tym likwidacja i wycofanie na cele osobiste)",
}

#: Jedyna przyczyna, przy której wartość niezamortyzowana jest kosztem
#: uzyskania przychodu — art. 23 ust. 1 pkt 1 in fine ustawy o PIT mówi o
#: „odpłatnym zbyciu".
PRZYCZYNA_ODPLATNE_ZBYCIE = "S"

#: Kod „I” obejmuje likwidację i wycofanie na cele osobiste, a los wartości niezamortyzowanej jest przy nich
#: różny. Strata z likwidacji jest kosztem, chyba że środek stracił przydatność gospodarczą przez zmianę
#: rodzaju działalności (art. 23 ust. 1 pkt 6 ustawy o PIT). Wycofanie na cele osobiste kosztu nie daje.
POWODY_INNEGO_ZBYCIA = {
    "likwidacja": "likwidacja, np. zużycie albo zniszczenie",
    "likwidacja_zmiana_dzialalnosci": "likwidacja przez zmianę rodzaju działalności",
    "cele_osobiste": "wycofanie na cele osobiste albo inny powód",
}
POWOD_LIKWIDACJA = "likwidacja"


@dataclass(frozen=True)
class WynikZbycia:
    srodek_trwaly_id: int
    #: Miesiąc zbycia ('YYYY-MM') — ostatni z pełną ratą amortyzacji.
    miesiac: str
    #: Wartość początkowa minus suma zaksięgowanych odpisów.
    wartosc_niezamortyzowana: Decimal
    #: Przychód ze zbycia: albo zaksięgowany tym samym wpisem (kol. 10),
    #: albo odczytany z wpisu faktury wskazanej przez wołającego.
    przychod: Decimal
    #: Wpis KPiR utworzony przez to zbycie; `None`, gdy nie było czego
    #: księgować (składnik w pełni zamortyzowany, przychód na fakturze).
    kpir_wpis_id: int | None
    #: Wiersz `wylaczenie_ze_skladki`; `None`, gdy nie ma czego wyłączać.
    wylaczenie_id: int | None
    #: Wypełnione, gdy program ŚWIADOMIE nie zaksięgował kosztu, bo
    #: przyczyna zbycia rządzi się innym przepisem niż art. 23 ust. 1
    #: pkt 1 (odpłatne zbycie).
    koszt_pominiety_powod: str | None
    #: Raty za zamknięte miesiące bez zaksięgowanego odpisu: (miesiąc, kwota). Do księgi już nie wrócą.
    luki: tuple[tuple[str, Decimal], ...] = ()


@dataclass(frozen=True)
class WpisFakturyDoZbycia:
    """Wpis KPiR przychodu, który można wskazać przy zbyciu składnika."""

    id: int
    miesiac: str
    #: Numer dowodu (kol. 4); pusty, gdy wpis go nie ma.
    dowod: str
    opis: str
    #: Kol. 11 wpisu.
    przychod: Decimal
    #: Kol. 11 pomniejszona o to, co już wyłączono z podstawy składki.
    dostepny: Decimal
    #: `True`: przychód wpisany ręcznie, bez faktury z programu (`zrodlo_id` NULL).
    reczny: bool

    @property
    def zrodlo(self) -> str:
        """Napis o pochodzeniu wpisu dla okna, strony i CLI."""
        return "wpis ręczny" if self.reczny else "faktura z programu"


#: Wpis korekty (`zrodlo_typ` faktura) i wpis faktury, którą koryguje, z tego samego miesiąca.
#: Korekta z tego miesiąca ma kol. 11 już w przychodzie faktury pierwotnej, więc sama nie jest
#: pozycją listy zbycia. Korekta korekty nie wchodzi tu: jej pierwotny to korekta, a ta nie ma
#: własnej grupy, więc zostaje osobną pozycją.
_SQL_KOREKTY_ZLOZONE = """
    SELECT k.id, o.id
      FROM kpir_wpis AS k
      JOIN faktura_sprzedazy AS kf ON kf.id = k.zrodlo_id
      JOIN faktura_sprzedazy AS f ON f.id = kf.koryguje_fakture_id
      JOIN kpir_wpis AS o ON o.zrodlo_typ = 'faktura_sprzedazy' AND o.zrodlo_id = f.id
     WHERE k.zrodlo_typ = 'faktura_sprzedazy'
       AND o.miesiac = k.miesiac
       AND f.koryguje_fakture_id IS NULL
"""


def _korekty_zlozone(conn: sqlite3.Connection) -> dict[int, int]:
    """Wpis korekty -> wpis faktury pierwotnej, w tym samym miesiącu."""
    return {korekta: pierwotna for korekta, pierwotna in conn.execute(_SQL_KOREKTY_ZLOZONE).fetchall()}


def _grupa_wpisu(zlozone: dict[int, int], wpis_id: int) -> list[int]:
    """Wpis faktury pierwotnej i wpisy jej korekt z tego miesiąca. Całość to jedna pozycja
    listy zbycia: przychód i wyłączenia z podstawy liczą się na całą grupę."""
    return [wpis_id, *(korekta for korekta, pierwotna in zlozone.items() if pierwotna == wpis_id)]


def _suma_kol11(conn: sqlite3.Connection, wpisy: list[int]) -> Decimal:
    return sum(
        (
            Decimal(conn.execute("SELECT kol11_razem_przychod FROM kpir_wpis WHERE id = ?", (wpis,)).fetchone()[0])
            for wpis in wpisy
        ),
        Decimal("0"),
    )


def _suma_wylaczen(conn: sqlite3.Connection, wpisy: list[int]) -> Decimal:
    """Przychód już wyłączony z podstawy składki na wpisach grupy (także na korekcie wpisanej
    przed tym, zanim korekta przestała być osobną pozycją)."""
    return sum(
        (
            Decimal(w[0])
            for wpis in wpisy
            for w in conn.execute(
                "SELECT przychod FROM wylaczenie_ze_skladki WHERE kpir_wpis_id = ?", (wpis,)
            ).fetchall()
        ),
        Decimal("0"),
    )


def wpisy_faktur_do_zbycia(conn: sqlite3.Connection) -> tuple[WpisFakturyDoZbycia, ...]:
    """Wpisy faktur sprzedaży z programu, z których coś jeszcze można wyłączyć z podstawy
    składki, od najnowszego miesiąca. Na liście są też przychody wpisane ręcznie (`zrodlo_id`
    NULL, `zrodlo_typ` ten sam co faktury). Okno, strona i CLI czytają tę samą funkcją."""
    zlozone = _korekty_zlozone(conn)
    wynik: list[WpisFakturyDoZbycia] = []
    for wpis_id, miesiac, zrodlo_id, dowod, opis in conn.execute(
        "SELECT id, miesiac, zrodlo_id, kol4_nr_dowodu, kol8_opis FROM kpir_wpis "
        "WHERE zrodlo_typ = 'faktura_sprzedazy' ORDER BY miesiac DESC, id DESC"
    ).fetchall():
        if wpis_id in zlozone:
            continue
        grupa = _grupa_wpisu(zlozone, wpis_id)
        przychod = _suma_kol11(conn, grupa)
        dostepny = przychod - _suma_wylaczen(conn, grupa)
        if dostepny > 0:
            wynik.append(
                WpisFakturyDoZbycia(
                    id=wpis_id,
                    miesiac=miesiac,
                    dowod=dowod or "",
                    opis=opis or "",
                    przychod=przychod,
                    dostepny=dostepny,
                    reczny=zrodlo_id is None,
                )
            )
    return tuple(wynik)


def opis_zapisu_zbycia(zbycie: WynikZbycia) -> str:
    """Zdania o zapisie zbycia dla okna i strony, ten sam skutek co wypis CLI. Bez nowego wpisu KPiR
    nie pisze się `id=None`, a koszt pominięty przy przyczynie innej niż odpłatne zbycie idzie jako
    ostrzeżenie: wartość niezamortyzowana wtedy nie trafia do księgi i użytkownik sam decyduje."""
    if zbycie.kpir_wpis_id is None:
        zdania = ["Zbycie zapisane bez nowego wpisu w KPiR."]
    else:
        zdania = [f"Zbycie zapisane (kpir_wpis id={zbycie.kpir_wpis_id})."]
    if zbycie.wylaczenie_id is not None:
        zdania.append(
            "Przychód i koszt WYŁĄCZONE z podstawy składki zdrowotnej (art. 81 ust. 2zd pkt 3 u.ś.o.z.)."
        )
    if zbycie.luki:
        zdania.append(
            "Luka w odpisach za miesiące, których nie da się już zaksięgować (raty nie wrócą do księgi): "
            + "; ".join(f"{miesiac}: {formatuj_kwote(kwota)} zł" for miesiac, kwota in zbycie.luki)
            + "."
        )
    if zbycie.koszt_pominiety_powod:
        zdania.append(f"UWAGA: {zbycie.koszt_pominiety_powod}")
    return " ".join(zdania)


def zbadz_skladnik(
    conn: sqlite3.Connection,
    srodek_trwaly_id: int,
    *,
    data_zbycia: date,
    przyczyna: str,
    dokument: str,
    przychod: Decimal = Decimal("0"),
    przychod_z_kpir_wpisu_id: int | None = None,
    powod_innego: str | None = None,
    ubezpieczony_dobrowolnie: bool | None = None,
) -> WynikZbycia:
    """Zapisuje wyjście składnika majątku z firmy: zatrzymuje
    amortyzację, księguje skutki i wyłącza je z podstawy składki
    zdrowotnej.

    TRZY REGUŁY, KAŻDA Z INNEGO PRZEPISU.

    1. Amortyzacja kończy się z miesiącem zbycia WŁĄCZNIE — art. 22h
       ust. 1 pkt 1 ustawy o PIT („do końca tego miesiąca, w którym
       [...] zbyto"). Dlatego funkcja odmawia, dopóki raty za OTWARTE
       miesiące do tego miesiąca nie są zaksięgowane: policzona wcześniej wartość
       niezamortyzowana byłaby zawyżona o brakujące odpisy. Raty za miesiące ZAMKNIĘTE
       nie blokują, bo ich już nie da się zaksięgować; koszt liczy odpisy dokonane, a
       dziennik zbycia wymienia takie raty.
    2. Przy ODPŁATNYM zbyciu wartość niezamortyzowana jest kosztem —
       art. 23 ust. 1 pkt 1 in fine. Jest kosztem także przy likwidacji,
       chyba że wymusiła ją zmiana rodzaju działalności (art. 23 ust. 1
       pkt 6). Kod „I” tego nie rozróżnia, więc przy niezamortyzowanej
       wartości trzeba podać `powod_innego` z `POWODY_INNEGO_ZBYCIA`.
       Przy pozostałych przyczynach program kosztu NIE KSIĘGUJE i mówi o
       tym wprost.
    3. Przychód ze zbycia i odpowiadający mu koszt NIE wchodzą do
       podstawy wymiaru składki zdrowotnej — art. 81 ust. 2zd pkt 3
       u.ś.o.z. Obie kwoty lądują w `wylaczenie_ze_skladki`.

    PRZYCHÓD MA DWIE DROGI. Sprzedaż udokumentowana fakturą z tego
    programu jest już zaksięgowana wpisem faktury — wtedy podaje się
    `przychod_z_kpir_wpisu_id`, a funkcja odczyta z niego kwotę i nie
    zaksięguje przychodu drugi raz. Sprzedaż bez faktury (np. osobie
    prywatnej, na umowę) idzie przez `przychod`, który trafia do kol. 10
    („pozostałe przychody" — pkt 8 objaśnień do wzoru księgi, Dz.U. 2025
    poz. 1299). Wpis faktury MUSI być z tego samego miesiąca co zbycie,
    inaczej wyłączenie trafiłoby do innego okresu niż przychód, który
    wyłącza.

    LIKWIDACJA SAMOCHODU wymaga odpowiedzi `ubezpieczony_dobrowolnie` (art. 23 ust. 1 pkt 48 ustawy o PIT):
    strata z utraty lub likwidacji samochodu nie jest kosztem, jeśli samochód nie był objęty ubezpieczeniem
    dobrowolnym. Bez odpowiedzi odmowa, a przy `False` koszt wynosi 0 z ostrzeżeniem. Odpowiedź zapisuje się przy
    zbyciu, bo to fakt o chwili zdarzenia.

    Przy `przychod_z_kpir_wpisu_id` wolno podać RÓWNIEŻ `przychod` — jako
    część wpisu przypadającą na ten składnik. Faktura bywa i za sprzedany
    sprzęt, i za usługę; bywa też za dwa składniki naraz. Bez podania
    kwoty wyłączana jest cała kolumna 11 wpisu (po korektach tej faktury z tego
    miesiąca), a suma wyłączeń
    przypisanych do jednego wpisu nigdy nie może jej przekroczyć."""
    if przyczyna not in PRZYCZYNY_ZBYCIA:
        opis = ", ".join(PRZYCZYNY_ZBYCIA)
        raise ValueError(f"Nieznana przyczyna zbycia {przyczyna!r}. Dozwolone: {opis}.")
    if powod_innego is not None and (przyczyna != "I" or powod_innego not in POWODY_INNEGO_ZBYCIA):
        raise ValueError(
            f"Powód {powod_innego!r} nie pasuje do przyczyny {przyczyna!r}. Podaje się go tylko przy „I”: "
            f"{', '.join(POWODY_INNEGO_ZBYCIA)}."
        )
    if przychod < 0:
        raise ValueError("Przychód ze zbycia nie może być ujemny.")
    if not dokument.strip():
        raise ValueError("Dokument zbycia jest wymagany — bez niego nie ma śladu.")
    if przyczyna == PRZYCZYNA_ODPLATNE_ZBYCIE and przychod == 0 and przychod_z_kpir_wpisu_id is None:
        # Bez tego sprzedaż zapisze koszt i zero przychodu: podstawa składki
        # wyjdzie zawyżona o przychód, którego program nie wyłączył i nie zaksięgował.
        raise KpirError(
            "Odpłatne zbycie bez przychodu: podaj kwotę przychodu ze zbycia albo wskaż wpis KPiR, "
            "który już zaksięgował tę sprzedaż (z faktury albo wpisany ręcznie).",
            kod="kpir.zbycie_bez_przychodu",
        )

    miesiac = f"{data_zbycia.year:04d}-{data_zbycia.month:02d}"

    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        srodek = conn.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
        ).fetchone()
        if srodek is None:
            raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")
        if srodek["data_zbycia"]:
            raise KpirError(
                f"Składnik id={srodek_trwaly_id} jest już zbyty "
                f"({srodek['data_zbycia']}). Ewidencja nie zna cofania zbycia.", kod="kpir.zbycie_niemozliwe")
        if data_zbycia < date.fromisoformat(srodek["data_przyjecia"]):
            raise KpirError(
                f"Data zbycia {data_zbycia.isoformat()} jest wcześniejsza niż "
                f"data przyjęcia {srodek['data_przyjecia']}.", kod="kpir.zbycie_niemozliwe")

        kpir_model.wymagaj_remanent(conn, data_zbycia.year)
        kpir_model.wymagaj_miesiac_otwarty(conn, miesiac)

        niezaksiegowane = [
            p for p in plan_odpisow(conn, srodek_trwaly_id) if p.miesiac <= miesiac and not p.zaksiegowany
        ]
        # Bez odpisów sprzed programu raty z lat bez remanentu nie dają się zaksięgować i nie ma czym ich zastąpić:
        # zbycie zawyżyłoby wartość niezamortyzowaną, więc odmawia z instrukcją.
        if srodek["odpisy_przed_programem_do"] is None:
            bez_remanentu = [
                p.miesiac
                for p in niezaksiegowane
                if not kpir_model.czy_remanent_istnieje(conn, int(p.miesiac[:4]), "poczatkowy")
            ]
            if bez_remanentu:
                raise KpirError(
                    f"Składnik id={srodek_trwaly_id} ma raty za {', '.join(bez_remanentu)} z lat bez remanentu "
                    "początkowego, a program nie zna odpisów z tamtych lat. Podaj ich sumę i ostatni objęty miesiąc: "
                    f"`srodki-trwale uzupelnij --id {srodek_trwaly_id} --rok-eksportu RRRR --odpisy-przed KWOTA --odpisy-przed-do RRRR-MM`. "
                    "Bez tego wartość niezamortyzowana byłaby zawyżona, więc nic nie zapisano.",
                    kod="kpir.zbycie_brak_odpisow_przed_programem",
                )
        # Rata za miesiąc otwarty jeszcze da się zaksięgować, więc zbycie na nią czeka. Rata za miesiąc
        # zamknięty już nie wróci do księgi, a zamknięcie miesiąca jeszcze nie sprawdza, czy rata jest
        # zaksięgowana, więc luka w zamkniętym miesiącu jest możliwa. Wtedy zbycie idzie dalej, bo koszt liczy
        # odpisy DOKONANE (art. 23 ust. 1 pkt 1 in fine), a lukę zapisuje dziennik zbycia.
        brakujace = [p.miesiac for p in niezaksiegowane if da_sie_zaksiegowac_odpis(conn, p.miesiac)]
        luki = tuple((p.miesiac, p.kwota) for p in niezaksiegowane if p.miesiac not in brakujace)
        if brakujace:
            raise KpirError(
                f"Do miesiąca zbycia ({miesiac}) brakuje odpisów za otwarte miesiące: "
                f"{', '.join(brakujace)}. Zaksięguj je przed zbyciem: amortyzacja biegnie do końca miesiąca "
                "zbycia włącznie (art. 22h ust. 1 pkt 1), więc bez tych rat wartość niezamortyzowana "
                "wyszłaby zawyżona.", kod="kpir.zbycie_niemozliwe")

        # Straż symetryczna do `brakujace`: odpis za miesiąc PO zbyciu jest
        # kosztem składnika, którego w firmie już nie ma. Nic go wcześniej nie
        # blokowało (miesiąc przyszły nie jest zamknięty), a po zbyciu
        # `plan_odpisow` ucina plan i taki odpis znika z widoku, zostając w
        # księdze. Zbycie musi odmówić, dopóki ktoś tego nie wystornuje.
        po_zbyciu = [
            w["miesiac"]
            for w in conn.execute(
                "SELECT miesiac FROM odpis_amortyzacyjny "
                "WHERE srodek_trwaly_id = ? AND miesiac > ? ORDER BY miesiac",
                (srodek_trwaly_id, miesiac),
            ).fetchall()
        ]
        # Odpisy sprzed programu obejmujące miesiące PO zbyciu odejmują się od wartości niezamortyzowanej, a składnika
        # już nie ma: koszt zbycia wyszedłby zaniżony. Odmowa przed zapisem, bo tej kwoty po zbyciu nie da się poprawić.
        przed_do = srodek["odpisy_przed_programem_do"]
        if srodek["odpisy_przed_programem"] is not None and przed_do is not None and przed_do > miesiac:
            raise KpirError(
                f"Odpisy sprzed programu obejmują miesiące do {przed_do}, czyli PO zbyciu ({miesiac}). Ich kwota "
                "zaniżyłaby koszt zbycia. Popraw kartotekę (`srodki-trwale uzupelnij --id "
                f"{srodek_trwaly_id} --rok-eksportu RRRR --odpisy-przed-do RRRR-MM`), zanim zapiszesz zbycie.",
                kod="kpir.zbycie_odpisy_przed_za_miesiac_zbycia",
            )
        if po_zbyciu:
            raise KpirError(
                f"W księdze są odpisy tego składnika za miesiące PO zbyciu "
                f"({miesiac}): {', '.join(po_zbyciu)}. Amortyzacja kończy się z "
                "miesiącem zbycia włącznie (art. 22h ust. 1 pkt 1), więc te raty "
                "są kosztem składnika, którego już nie ma — wystornuj je w "
                "bieżącym otwartym miesiącu, zanim zapiszesz zbycie.", kod="kpir.zbycie_niemozliwe")

        # Suma WYŁĄCZNIE do miesiąca zbycia. Straż wyżej i tak nie przepuści
        # późniejszych rat, ale wartość niezamortyzowana jest kwotą kosztu
        # wpisywaną do księgi i nie może zależeć od tego, czy druga straż
        # kiedyś zostanie poluzowana.
        suma_odpisow = sum(
            (
                Decimal(w["kwota"])
                for w in conn.execute(
                    "SELECT kwota FROM odpis_amortyzacyjny "
                    "WHERE srodek_trwaly_id = ? AND miesiac <= ?",
                    (srodek_trwaly_id, miesiac),
                ).fetchall()
            ),
            Decimal("0"),
        )
        wartosc_niezamortyzowana = (
            Decimal(srodek["wartosc_poczatkowa"]) - suma_odpisow - Decimal(srodek["odpisy_przed_programem"] or "0")
        )

        czy_samochod = samochod_wymaga_ubezpieczenia(srodek["kst"])
        likwidacja_samochodu = czy_samochod and powod_innego == POWOD_LIKWIDACJA
        if likwidacja_samochodu and ubezpieczony_dobrowolnie is None:
            raise KpirError(
                "Likwidacja samochodu: podaj, czy samochód był objęty ubezpieczeniem dobrowolnym. Strata z "
                "likwidacji samochodu nie jest kosztem, jeśli nie był (art. 23 ust. 1 pkt 48 ustawy o PIT), więc "
                "bez tej odpowiedzi program nie policzy kosztu. Zbycia nie da się cofnąć, więc nic nie zapisano.",
                kod="kpir.zbycie_bez_ubezpieczenia",
            )
        if przyczyna == "I" and powod_innego is None and wartosc_niezamortyzowana > 0:
            raise KpirError(
                f"Składnik ma niezamortyzowane {wartosc_niezamortyzowana} zł. Przy likwidacji to koszt, chyba że "
                "wymusiła ją zmiana rodzaju działalności (art. 23 ust. 1 pkt 6 ustawy o PIT), a przy wycofaniu na "
                "cele osobiste kosztu nie ma. Wskaż powód: likwidacja, likwidacja przez zmianę rodzaju "
                "działalności albo cele osobiste. Zbycia nie da się cofnąć, więc nic nie zapisano.",
                kod="kpir.zbycie_bez_powodu",
            )

        if przychod_z_kpir_wpisu_id is not None:
            wpis_przychodu = conn.execute(
                "SELECT miesiac FROM kpir_wpis WHERE id = ?",
                (przychod_z_kpir_wpisu_id,),
            ).fetchone()
            if wpis_przychodu is None:
                raise KpirError(
                    f"Nie ma wpisu księgi id={przychod_z_kpir_wpisu_id}.", kod="kpir.zbycie_niemozliwe")
            if wpis_przychodu["miesiac"] != miesiac:
                raise KpirError(
                    f"Wpis id={przychod_z_kpir_wpisu_id} jest z miesiąca "
                    f"{wpis_przychodu['miesiac']}, a zbycie z {miesiac}. Wyłączenie "
                    "z podstawy składki musi trafić w ten sam miesiąc co przychód, "
                    "który wyłącza.", kod="kpir.zbycie_niemozliwe")
            zlozone = _korekty_zlozone(conn)
            if przychod_z_kpir_wpisu_id in zlozone:
                raise KpirError(
                    f"Wpis id={przychod_z_kpir_wpisu_id} to korekta faktury z tego samego miesiąca "
                    f"(faktura pierwotna: wpis id={zlozone[przychod_z_kpir_wpisu_id]}). Jej przychód "
                    "jest już we wpisie faktury pierwotnej, więc wskaż ten wpis.",
                    kod="kpir.zbycie_niemozliwe",
                )
            grupa = _grupa_wpisu(zlozone, przychod_z_kpir_wpisu_id)
            kol11 = _suma_kol11(conn, grupa)
            # Wpis bez przychodu (np. odpis z tego miesiąca, kol. 11 = 0) nie jest sprzedażą. Bez tej odmowy zbycie
            # zapisałoby się z przychodem zero, a podstawa składki wyszłaby zawyżona o przychód, którego nie ma.
            if kol11 <= 0:
                raise KpirError(
                    f"Wpis id={przychod_z_kpir_wpisu_id} nie ma przychodu (kol. 11 = {formatuj_kwote(kol11)} zł), więc nie "
                    "wskazuje sprzedaży. Wskaż wpis, który zaksięgował przychód ze zbycia (`srodki-trwale wpisy-zbycia`).",
                    kod="kpir.zbycie_niemozliwe",
                )
            # Kwota wyłączana może być MNIEJSZA niż cały wpis: jedna faktura
            # bywa i za sprzedany sprzęt, i za usługę, a bywa też za dwa
            # składniki naraz. Bez tego rozróżnienia dwa zbycia z jednej
            # faktury dawały dwa pełne wyłączenia, czyli wyłączenie kwoty,
            # której w księdze nigdy nie było.
            przychod_zbycia = przychod if przychod > 0 else kol11
            juz_wylaczone = _suma_wylaczen(conn, grupa)
            if juz_wylaczone + przychod_zbycia > kol11:
                raise KpirError(
                    f"Wpis id={przychod_z_kpir_wpisu_id} ma przychód {kol11} zł, "
                    f"z czego {juz_wylaczone} zł jest już wyłączone z podstawy "
                    f"składki. Wyłączenie kolejnych {przychod_zbycia} zł "
                    "przekroczyłoby kwotę, która w ogóle jest w księdze. Podaj "
                    "część przypadającą na ten składnik przez `--przychod`.", kod="kpir.zbycie_niemozliwe")
        else:
            przychod_zbycia = przychod

        koszt_pominiety_powod: str | None = None
        if likwidacja_samochodu and ubezpieczony_dobrowolnie is False:
            koszt = Decimal("0")
            if wartosc_niezamortyzowana > 0:
                koszt_pominiety_powod = (
                    "Samochód nie był objęty ubezpieczeniem dobrowolnym, więc strata z likwidacji nie jest kosztem "
                    "(art. 23 ust. 1 pkt 48 ustawy o PIT). "
                    f"Wartość niezamortyzowana {wartosc_niezamortyzowana} zł została zapisana w ewidencji, ale nie "
                    "trafiła do księgi."
                )
        elif przyczyna == PRZYCZYNA_ODPLATNE_ZBYCIE or powod_innego == POWOD_LIKWIDACJA:
            koszt = wartosc_niezamortyzowana
        else:
            koszt = Decimal("0")
            opis_przyczyny = (
                PRZYCZYNY_ZBYCIA[przyczyna] if powod_innego is None else POWODY_INNEGO_ZBYCIA[powod_innego]
            )
            koszt_pominiety_powod = (
                f"Przyczyna zbycia to „{opis_przyczyny}”. Program księguje wartość niezamortyzowaną jako koszt przy "
                "odpłatnym zbyciu (art. 23 ust. 1 pkt 1 ustawy o PIT) i przy likwidacji, której nie wymusiła "
                "zmiana rodzaju działalności (art. 23 ust. 1 pkt 6). "
                f"Wartość niezamortyzowana {wartosc_niezamortyzowana} zł została zapisana w ewidencji, ale nie "
                "trafiła do księgi. Czy przy tej przyczynie jest kosztem, rozstrzyga właściciel."
            )

        # Do podstawy składki wyjmuje się koszt tylko przy odpłatnym zbyciu; koszt likwidacji w niej zostaje.
        koszt_wylaczany = koszt if przyczyna == PRZYCZYNA_ODPLATNE_ZBYCIE else Decimal("0")
        kwota_do_kol10 = przychod_zbycia if przychod_z_kpir_wpisu_id is None else Decimal("0")
        kpir_wpis_id: int | None = None
        if kwota_do_kol10 > 0 or koszt > 0:
            rok = data_zbycia.year
            lp = kpir_model._nastepny_lp(conn, rok)
            zero = str(Decimal("0"))
            cur = conn.execute(
                """
                INSERT INTO kpir_wpis (
                    rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis,
                    kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody,
                    kol11_razem_przychod, kol12_zakup_towarow,
                    kol13_koszty_uboczne_zakupu, kol14_wynagrodzenia,
                    kol15_pozostale_wydatki, kol16_razem_wydatki, kol18_koszty_br,
                    zrodlo_typ, zrodlo_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dowod_wewnetrzny', ?)
                """,
                (
                    rok,
                    lp,
                    miesiac,
                    data_zbycia.isoformat(),
                    dokument,
                    f"Zbycie składnika majątku — {srodek['nazwa']}",
                    zero,
                    str(kwota_do_kol10),
                    str(kwota_do_kol10),
                    zero,
                    zero,
                    zero,
                    str(koszt),
                    str(koszt),
                    zero,
                    srodek_trwaly_id,
                ),
            )
            kpir_wpis_id = db.wymagany_lastrowid(cur)

        wylaczenie_id: int | None = None
        # Wyłączenie z podstawy składki dotyczy odpłatnego zbycia; koszt likwidacji w niej zostaje.
        if przychod_zbycia > 0 or koszt_wylaczany > 0:
            cur_wyl = conn.execute(
                """
                INSERT INTO wylaczenie_ze_skladki (
                    rok, miesiac, przychod, koszt, podstawa_prawna, opis,
                    srodek_trwaly_id, kpir_wpis_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data_zbycia.year,
                    miesiac,
                    str(przychod_zbycia),
                    str(koszt_wylaczany),
                    "art. 81 ust. 2zd pkt 3 u.ś.o.z.",
                    f"Zbycie składnika majątku — {srodek['nazwa']} ({dokument})",
                    srodek_trwaly_id,
                    # Wskazuje wpis, z którego pochodzi WYŁĄCZANY PRZYCHÓD —
                    # przy sprzedaży fakturą jest to wpis faktury, nie wpis
                    # kosztowy utworzony tutaj. Po tym kluczu chodzi straż
                    # „ile z tego wpisu zostało już wyłączone"; wpis kosztowy
                    # i tak wiąże `srodek_trwaly.kpir_wpis_zbycia_id`.
                    przychod_z_kpir_wpisu_id
                    if przychod_z_kpir_wpisu_id is not None
                    else kpir_wpis_id,
                ),
            )
            wylaczenie_id = db.wymagany_lastrowid(cur_wyl)

        # Ostatnia straż, na całym miesiącu: nie da się wyłączyć z podstawy
        # składki więcej przychodu, niż go w tym miesiącu w księdze jest.
        # Przekroczenie oznacza podstawę zaniżoną o kwotę, której nigdzie nie
        # widać — i tak właśnie wyglądał błąd z dwoma zbyciami z jednej
        # faktury, zanim doszła kontrola per wpis wyżej.
        przychod_ksiegi = sum(
            (
                Decimal(w["kol11_razem_przychod"])
                for w in conn.execute(
                    "SELECT kol11_razem_przychod FROM kpir_wpis WHERE miesiac = ?",
                    (miesiac,),
                ).fetchall()
            ),
            Decimal("0"),
        )
        przychod_wylaczony = sum(
            (
                Decimal(w["przychod"])
                for w in conn.execute(
                    "SELECT przychod FROM wylaczenie_ze_skladki WHERE miesiac = ?",
                    (miesiac,),
                ).fetchall()
            ),
            Decimal("0"),
        )
        if przychod_wylaczony > przychod_ksiegi:
            raise KpirError(
                f"Po tym zbyciu wyłączony przychód miesiąca {miesiac} wyniósłby "
                f"{przychod_wylaczony} zł przy {przychod_ksiegi} zł przychodu w "
                "księdze. Nie da się wyłączyć z podstawy składki więcej, niż w "
                "tym miesiącu w ogóle zaksięgowano.", kod="kpir.zbycie_niemozliwe")

        conn.execute(
            """
            UPDATE srodek_trwaly SET
                data_zbycia = ?, przyczyna_zbycia = ?, dokument_zbycia = ?,
                kpir_wpis_zbycia_id = ?, ubezpieczony_przy_zbyciu = ?
            WHERE id = ?
            """,
            (
                data_zbycia.isoformat(),
                przyczyna,
                dokument,
                kpir_wpis_id,
                None if ubezpieczony_dobrowolnie is None else int(ubezpieczony_dobrowolnie),
                srodek_trwaly_id,
            ),
        )
        dziennik.zapisz(
            conn,
            operacja="zbycie_skladnika_majatku",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed={"id": srodek_trwaly_id, "data_zbycia": None},
            dane_po={
                "id": srodek_trwaly_id,
                "data_zbycia": data_zbycia.isoformat(),
                "przyczyna": przyczyna,
                "dokument": dokument,
                "wartosc_niezamortyzowana": str(wartosc_niezamortyzowana),
                "przychod": str(przychod_zbycia),
                "koszt_zaksiegowany": str(koszt),
                "kpir_wpis_id": kpir_wpis_id,
                "wylaczenie_id": wylaczenie_id,
                "raty_niezaksiegowane_w_zamknietych": [miesiac_luki for miesiac_luki, _kwota in luki],
                "ubezpieczony_dobrowolnie": ubezpieczony_dobrowolnie,
            },
        )

    return WynikZbycia(
        srodek_trwaly_id=srodek_trwaly_id,
        miesiac=miesiac,
        wartosc_niezamortyzowana=wartosc_niezamortyzowana,
        przychod=przychod_zbycia,
        kpir_wpis_id=kpir_wpis_id,
        wylaczenie_id=wylaczenie_id,
        koszt_pominiety_powod=koszt_pominiety_powod,
        luki=luki,
    )


# --- widok (ewidencja: nazwa, data przyjęcia, wartość początkowa, KŚT,
# metoda i stawka amortyzacji, dotychczasowe odpisy, wartość netto; plan
# odpisów i informacja, które odpisy trafiły już do księgi) — funkcje
# czysto odczytowe, ten
# sam wzorzec co `kpir.widok` i `faktury.widok`: GUI odbiera gotowe
# struktury z gotowym `Decimal`, nigdy nie liczy netto ani odpisu samo
# ---


@dataclass(frozen=True)
class WierszSrodkaTrwalego:
    id: int
    nazwa: str
    kst: str
    data_przyjecia: str
    wartosc_poczatkowa: Decimal
    metoda_amortyzacji: str
    stawka_amortyzacji_roczna: Decimal
    odpis_miesieczny: Decimal
    dotychczasowe_odpisy: Decimal
    wartosc_netto: Decimal
    #: Data zbycia ('YYYY-MM-DD') albo `None`, gdy składnik nadal jest w
    #: firmie. Składnik zbyty zostaje w ewidencji — wykreślenie zabrałoby
    #: podstawę zaksięgowanym już odpisom.
    data_zbycia: str | None = None
    przyczyna_zbycia: str | None = None
    #: Kategoria samochodu osobowego (lit. a–c) albo `None`. Czyta ją `jest_samochod_osobowy`, bo
    #: KŚT 745 jest samochodem osobowym tylko z kategorią.
    kategoria_samochodu: str | None = None
    #: Odpowiedź, czy KŚT 745 jest samochodem osobowym: 1 osobowy, 0 nieosobowy, `None` nie zapytano.
    samochod_osobowy: int | None = None


def _dzis() -> date:
    return zegar.teraz().date()


def _odpis_miesieczny_wiersza(conn: sqlite3.Connection, srodek_trwaly_id: int) -> Decimal:
    """Odpis pokazywany w ewidencji: rata bieżącego miesiąca z planu, a gdy jej nie ma (plan jeszcze nie
    wystartował albo już się skończył), pierwsza niezaksięgowana rata. Plan niesie zmiany stawki na rok
    (art. 22i ust. 9) i zawieszenie, więc pierwsza rata planu nie jest tym, co księguje się w danym roku."""
    plan = plan_odpisow(conn, srodek_trwaly_id)
    biezacy = _dzis().strftime("%Y-%m")
    for pozycja in plan:
        if pozycja.miesiac == biezacy:
            return pozycja.kwota
    for pozycja in plan:
        if not pozycja.zaksiegowany:
            return pozycja.kwota
    return Decimal("0")


def wszystkie_srodki_trwale(conn: sqlite3.Connection) -> tuple[WierszSrodkaTrwalego, ...]:
    """Cała ewidencja środków trwałych, posortowana po dacie przyjęcia —
    NIGDY wpisów z tabeli `remanent` (
: "środki trwałe [...] NIE wchodzą do spisu z natury. To
    dwie różne ewidencje" — ten widok czyta wyłącznie `srodek_trwaly` i
    `odpis_amortyzacyjny`, nigdy `remanent`)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM srodek_trwaly ORDER BY data_przyjecia, id"
    ).fetchall()

    wynik: list[WierszSrodkaTrwalego] = []
    for w in wiersze:
        wartosc = Decimal(w["wartosc_poczatkowa"])
        stawka = Decimal(w["stawka_amortyzacji_roczna"])
        odpisy = conn.execute(
            "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (w["id"],)
        ).fetchall()
        # Suma w Pythonie, nie `SUM` SQL — SQLite liczyłby SUM na TEXT
        # przez konwersję do REAL (float), dokładnie ten błąd reprezentacji,
        # który migracja 0009 naprawiła dla `faktura_zakupu`. Kwoty pieniężne
        # sumujemy WYŁĄCZNIE przez `Decimal`.
        dotychczasowe = sum((Decimal(o["kwota"]) for o in odpisy), Decimal("0")) + Decimal(
            w["odpisy_przed_programem"] or "0"
        )
        wynik.append(
            WierszSrodkaTrwalego(
                id=w["id"],
                nazwa=w["nazwa"],
                kst=w["kst"],
                data_przyjecia=w["data_przyjecia"],
                wartosc_poczatkowa=wartosc,
                metoda_amortyzacji=w["metoda_amortyzacji"],
                stawka_amortyzacji_roczna=stawka,
                odpis_miesieczny=_odpis_miesieczny_wiersza(conn, w["id"]),
                dotychczasowe_odpisy=dotychczasowe,
                wartosc_netto=wartosc - dotychczasowe,
                data_zbycia=w["data_zbycia"],
                przyczyna_zbycia=w["przyczyna_zbycia"],
                kategoria_samochodu=w["kategoria_samochodu"],
                samochod_osobowy=w["samochod_osobowy"],
            )
        )
    return tuple(wynik)


def liczba_rat(wartosc_poczatkowa: Decimal, stawka_amortyzacji_roczna: Decimal) -> int:
    """Liczba miesięcy do pełnego zamortyzowania środka — ostatnia rata
    bywa mniejsza niż `odpis_miesieczny` (reszta, żeby suma odpisów nie
    przekroczyła wartości początkowej), więc liczba rat to pełne raty
    plus jedna niepełna, jeśli reszta zostaje."""
    rata = odpis_miesieczny(wartosc_poczatkowa, stawka_amortyzacji_roczna)
    if rata <= 0:
        return 0
    pelne_raty = int(wartosc_poczatkowa // rata)
    reszta = wartosc_poczatkowa - (rata * pelne_raty)
    return pelne_raty + (1 if reszta > 0 else 0)


def _nastepny_miesiac(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def miesiac_pierwszego_odpisu(data_przyjecia: date) -> str:
    """'YYYY-MM' pierwszego miesiąca, za który wolno zrobić odpis.

    Amortyzacji dokonuje się „począwszy od pierwszego miesiąca
    NASTĘPUJĄCEGO po miesiącu, w którym ten środek lub wartość
    wprowadzono do ewidencji" — art. 22h ust. 1 pkt 1 ustawy o podatku
    dochodowym od osób fizycznych (t.j. Dz.U. 2026 poz. 592). Miesiąc
    przyjęcia odpisu NIE MA, choćby przyjęcie wypadło pierwszego dnia.

    Program liczył plan od miesiąca przyjęcia i przez to przesuwał całą
    amortyzację o miesiąc do przodu — łącznie z ratą ostatnią."""
    rok, miesiac_nr = _nastepny_miesiac(data_przyjecia.year, data_przyjecia.month)
    return f"{rok:04d}-{miesiac_nr:02d}"


def komunikat_odpisu_przyszlego_miesiaca(miesiac: str, biezacy: str) -> str | None:
    """Zdanie odmowy, gdy odpis za `miesiac` ('YYYY-MM') byłby za miesiąc przyszły wobec `biezacy` ('YYYY-MM'),
    albo `None`. Odpis księguje się za miesiąc miniony albo bieżący: odpis za przyszły miesiąc wchodzi do ewidencji
    przed czasem, a zbycie składnika przed tym miesiącem odmawia go potem na zawsze (art. 22h ust. 1 pkt 1 ustawy o PIT).
    Tę samą odmowę wołają tor KPiR i tor ksiąg, każdy ze swoim zegarem."""
    if miesiac <= biezacy:
        return None
    return (
        f"Odpis za {miesiac} to miesiąc przyszły (bieżący: {biezacy}). Odpis księguje się za miesiąc "
        "miniony albo bieżący."
    )


@dataclass(frozen=True)
class PozycjaPlanuOdpisow:
    miesiac: str
    kwota: Decimal
    #: `True`, gdy ten miesiąc ma już odpowiadający wpis w
    #: `odpis_amortyzacyjny` (a więc i w KPIR) — `False` dla rat dopiero
    #: zaplanowanych.
    zaksiegowany: bool
    kpir_wpis_id: int | None


def da_sie_zaksiegowac_odpis(conn: sqlite3.Connection, miesiac: str) -> bool:
    """Czy odpis za `miesiac` ('YYYY-MM') da się jeszcze zaksięgować: rok ma remanent początkowy (jest prowadzony
    w KPiR) i miesiąc jest otwarty. To te same warunki, na których `odpis` odmawia (`wymagaj_remanent`,
    `wymagaj_miesiac_otwarty`). Rata, dla której warunek nie zachodzi, nie wróci do księgi. Koniec KPiR
    (zakończenie, przekształcenie) tej funkcji nie zna: bierze go wołający przez `podatki.cit.koniec_kpir`."""
    return kpir_model.czy_remanent_istnieje(conn, int(miesiac[:4]), "poczatkowy") and not kpir_model.czy_miesiac_zamkniety(
        conn, miesiac
    )


#: Największa liczba miesięcy, po których plan dopisuje raty po odpisach sprzed programu. Więcej to odmowa.
_MAKS_RAT_DOPISANYCH = amortyzacja_stawki.MAKS_MIESIECY_PLANU


def kwota_efektywna_zaliczonych(przed: sqlite3.Row, odpisy_przed_programem: Decimal | None) -> Decimal | None:
    """Kwota odpisów sprzed programu, do której liczy się zaliczona część: nowa podana w tym samym wywołaniu,
    a w razie braku zapisana w kartotece. Bez żadnej nie ma czego porównać, więc zwraca None."""
    if odpisy_przed_programem is not None:
        return odpisy_przed_programem
    zapisana = przed["odpisy_przed_programem"]
    return None if zapisana is None else Decimal(zapisana)


def _sprawdz_odpisy_zaliczone(zaliczone: Decimal, odpisy_przed_programem: Decimal | None) -> Decimal:
    """Zaliczona część odpisów sprzed programu: od 0 do kwoty tych odpisów, z dokładnością do grosza. Bez kwoty
    odpisów sprzed programu zaliczona część nie ma punktu odniesienia i jest odmową."""
    if odpisy_przed_programem is None:
        raise KpirError(
            "Zaliczoną część odpisów sprzed programu podaje się razem z ich kwotą (`--odpisy-przed`). Bez kwoty "
            "odpisów nie ma czego zaliczyć.",
            kod="kpir.odpisy_zaliczone_bez_kwoty",
        )
    if not zaliczone.is_finite() or zaliczone < Decimal("0") or zaliczone > odpisy_przed_programem:
        raise KpirError(
            f"Kwota odpisów sprzed programu zaliczonych do kosztów ({zaliczone} zł) musi mieścić się od 0 do "
            f"kwoty odpisów sprzed programu ({odpisy_przed_programem} zł).",
            kod="kpir.odpisy_zaliczone_poza_zakresem",
        )
    if zaliczone != zaliczone.quantize(Decimal("0.01")):
        raise KpirError(
            f"Kwotę odpisów zaliczonych do kosztów podaje się z dokładnością do grosza, a podano {zaliczone}.",
            kod="kpir.odpisy_zaliczone_grosze",
        )
    return zaliczone.quantize(Decimal("0.01"))


def _sprawdz_odpisy_przed_programem(
    conn: sqlite3.Connection,
    srodek_trwaly_id: int | None,
    wartosc: Decimal,
    odpisy: Decimal | None,
    do: str | None,
    data_przyjecia: date,
    metoda: str,
) -> Decimal | None:
    """Odpisy sprzed programu podaje się razem: kwota bez miesiąca i miesiąc bez kwoty nie mówią, które raty objęły.
    Kwota mieści się między zerem a wartością początkową minus to, co już zaksięgowano, i ma najwyżej dwa miejsca po
    przecinku. `do` to miesiąc z przeszłości: nie przed miesiącem przyjęcia i nie w bieżącym miesiącu ani później.
    Żaden zaksięgowany odpis nie może leżeć w objętych miesiącach (do `do` włącznie), bo wtedy ta sama rata byłaby
    policzona dwa razy. Zwraca kwotę znormalizowaną do grosza (albo None, gdy odpisów nie podano)."""
    if (odpisy is None) != (do is None):
        raise KpirError(
            "Odpisy sprzed programu podaje się razem: kwotę i ostatni objęty miesiąc (RRRR-MM). Jedno bez drugiego "
            "nie mówi, które raty zostały policzone przed programem.",
            kod="kpir.odpisy_przed_niepelne",
        )
    if odpisy is None or do is None:
        return None
    if metoda == "jednorazowa":
        raise KpirError(
            "Odpisy sprzed programu nie łączą się z metodą jednorazową: cała wartość idzie w jednym odpisie, "
            "więc program nie wie, która jego część była już w latach przed programem. Podaj metodę liniową albo degresywną.",
            kod="kpir.odpisy_przed_metoda_jednorazowa",
        )
    if not odpisy.is_finite():
        # NaN i nieskończoność nie mają wykładnika liczbowego; odmawiamy przed jakimkolwiek porównaniem kwot.
        raise KpirError(
            f"Odpisy sprzed programu muszą być liczbą skończoną, a podano {odpisy}.",
            kod="kpir.odpisy_przed_nieskonczone",
        )
    if odpisy != odpisy.quantize(Decimal("0.01")):
        raise KpirError(
            f"Odpisy sprzed programu podaje się z dokładnością do grosza, a podano {odpisy}.",
            kod="kpir.odpisy_przed_grosze",
        )
    odpisy = odpisy.quantize(Decimal("0.01"))
    kpir_model.wymagaj_format_miesiaca(do)
    if do < data_przyjecia.strftime("%Y-%m"):
        raise KpirError(
            f"Odpisy sprzed programu nie mogą obejmować miesięcy przed przyjęciem środka ({do} < "
            f"{data_przyjecia.strftime('%Y-%m')}). Podaj ostatni miesiąc, za który odpisy były przed programem.",
            kod="kpir.odpisy_przed_do_przed_przyjeciem",
        )
    if do >= zegar.teraz().strftime("%Y-%m"):
        raise KpirError(
            f"Odpisy sprzed programu obejmują miesiące już przeszłe: {do} to bieżący albo późniejszy miesiąc.",
            kod="kpir.odpisy_przed_do_w_przyszlosci",
        )
    zaksiegowane = Decimal("0")
    if srodek_trwaly_id is not None:
        zaksiegowane = sum(
            (
                Decimal(w[0])
                for w in conn.execute(
                    "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_trwaly_id,)
                ).fetchall()
            ),
            Decimal("0"),
        )
        objete = conn.execute(
            "SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac <= ? LIMIT 1",
            (srodek_trwaly_id, do),
        ).fetchone()
        if objete is not None:
            raise KpirError(
                f"Za miesiące do {do} są już zaksięgowane odpisy tego składnika. Odpisy sprzed programu nie mogą "
                "ich obejmować, bo ta sama rata byłaby policzona dwa razy.",
                kod="kpir.odpisy_przed_objeta_ksiega",
            )
    if not Decimal("0") <= odpisy <= wartosc - zaksiegowane:
        raise KpirError(
            f"Odpisy sprzed programu ({formatuj_kwote(odpisy)} zł) muszą mieścić się między 0 a "
            f"{formatuj_kwote(wartosc - zaksiegowane)} zł: wartość początkowa minus zaksięgowane odpisy.",
            kod="kpir.odpisy_przed_zakres",
        )
    return odpisy


def _rozklad_po_odpisach_przed_programem(
    rozklad: list[tuple[str, Decimal]],
    reszta: Decimal,
    do: str,
    rata_roku: Callable[[str], Decimal],
    zaksiegowane: dict[str, Decimal],
    pomin: Callable[[str], bool],
) -> list[tuple[str, Decimal]]:
    """Plan po odpisach sprzed programu. Raty do `do` włącznie odpadają, bo ich kwotę mają te odpisy. Pozostałe mają
    sumować się dokładnie do `reszta` (wartość początkowa minus te odpisy). Raty już zaksięgowane niosą kwotę z księgi
    i się ich nie rusza. Nadwyżkę obcina się z końca. Niedobór: najpierw ostatnią niezaksięgowaną ratę dopełnia się do
    zwykłej raty miesięcznej jej roku (`rata_roku`, ze stawki roku zmienionej na rok, a nie z końcówki rozkładu), potem
    dopisuje pełne raty od kolejnych miesięcy, z pominięciem zawieszonych, a na końcu reszta. Gdy po odrzuceniu nie została żadna rata, dopisywanie zaczyna się od miesiąca po `do`.
    Przejrzanych miesięcy jest co najwyżej `_MAKS_RAT_DOPISANYCH`; więcej to odmowa, nie obcięcie planu."""
    wiersze: list[list[object]] = [
        [miesiac, zaksiegowane.get(miesiac, kwota), miesiac in zaksiegowane]
        for miesiac, kwota in rozklad
        if miesiac > do
    ]
    # Zaksięgowany odpis za miesiąc, którego rozkład już nie ma (skrócił się po zmianie stawki), niesie kwotę z księgi
    # i wchodzi do planu jako zaksięgowany, bo suma planu ma być równa reszcie.
    znane = {str(w[0]) for w in wiersze}
    wiersze += [
        [miesiac, kwota, True]
        for miesiac, kwota in sorted(zaksiegowane.items())
        if miesiac > do and miesiac not in znane
    ]
    wiersze.sort(key=lambda w: str(w[0]))
    nadwyzka = sum((Decimal(str(w[1])) for w in wiersze), Decimal("0")) - reszta
    for w in reversed(wiersze):
        if nadwyzka <= 0:
            break
        if w[2]:
            continue
        kwota = Decimal(str(w[1]))
        ciecie = min(nadwyzka, kwota)
        w[1] = kwota - ciecie
        nadwyzka -= ciecie
    wiersze = [w for w in wiersze if Decimal(str(w[1])) > 0 or w[2]]
    brak = reszta - sum((Decimal(str(w[1])) for w in wiersze), Decimal("0"))
    if brak > 0 and wiersze and not wiersze[-1][2]:
        rata = rata_roku(str(wiersze[-1][0]))
        dopelnienie = min(rata - Decimal(str(wiersze[-1][1])), brak)
        wiersze[-1][1] = Decimal(str(wiersze[-1][1])) + dopelnienie
        brak -= dopelnienie
    if brak > 0:
        miesiac_bazowy = str(wiersze[-1][0]) if wiersze else do
        rok, numer = int(miesiac_bazowy[:4]), int(miesiac_bazowy[5:7])
        przejrzane = 0
        while brak > 0:
            rok, numer = _nastepny_miesiac(rok, numer)
            przejrzane += 1
            if przejrzane > _MAKS_RAT_DOPISANYCH:
                raise KpirError(
                    f"Odpisy sprzed programu wymagałyby dopisania rat dalej niż {_MAKS_RAT_DOPISANYCH} miesięcy "
                    "od ostatniej raty planu. Sprawdź kwotę i miesiąc „do”.",
                    kod="kpir.odpisy_przed_plan_za_dlugi",
                )
            miesiac = f"{rok:04d}-{numer:02d}"
            if pomin(miesiac):
                continue
            kwota = min(rata_roku(miesiac), brak)
            wiersze.append([miesiac, kwota, False])
            brak -= kwota
    return [(str(w[0]), Decimal(str(w[1]))) for w in wiersze]


def plan_odpisow(conn: sqlite3.Connection, srodek_trwaly_id: int) -> tuple[PozycjaPlanuOdpisow, ...]:
    """Pełny harmonogram odpisów miesięcznych od miesiąca przyjęcia do
    pełnego zamortyzowania środka `srodek_trwaly_id`, z oznaczeniem,
    które raty mają już wpis w księdze (`zaksiegowany=True`,
    `kpir_wpis_id` ustawione) a które są dopiero planem."""
    conn.row_factory = sqlite3.Row
    srodek = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if srodek is None:
        raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")

    wartosc = Decimal(srodek["wartosc_poczatkowa"])
    stawka = Decimal(srodek["stawka_amortyzacji_roczna"])

    juz_zaksiegowane = {
        w["miesiac"]: w
        for w in conn.execute(
            "SELECT miesiac, kwota, kpir_wpis_id FROM odpis_amortyzacyjny "
            "WHERE srodek_trwaly_id = ?",
            (srodek_trwaly_id,),
        ).fetchall()
    }

    # Pierwsza rata przypada MIESIĄC PO przyjęciu — art. 22h ust. 1 pkt 1,
    # patrz `miesiac_pierwszego_odpisu`.
    data_przyjecia = date.fromisoformat(srodek["data_przyjecia"])
    metoda = srodek["metoda_amortyzacji"]
    if metoda == "jednorazowa":
        # Jednorazowy odpis nie wcześniej niż w miesiącu wprowadzenia (art. 22k ust. 8).
        pierwszy = f"{data_przyjecia.year:04d}-{data_przyjecia.month:02d}"
    else:
        pierwszy = miesiac_pierwszego_odpisu(data_przyjecia)
    rok, miesiac_nr = int(pierwszy[:4]), int(pierwszy[5:7])

    def pomin(miesiac_str: str) -> bool:
        # Zawieszenie (art. 22c pkt 5 ustawy o PIT) wyręcza odpis z planu, chyba że odpis za ten miesiąc
        # już jest w księdze. Pominięty miesiąc nie dostaje raty, więc rok stawki i wyrównanie grudniowe
        # liczą się po miesiącach, w których odpis faktycznie wypada.
        if miesiac_str in juz_zaksiegowane:
            return False
        return podatki_profil.odpis_zawieszony(
            conn, date(int(miesiac_str[:4]), int(miesiac_str[5:7]), 1)
        )

    # Stawki zmienione na rok (art. 22i ust. 9) wchodzą w plan tylko przy metodzie liniowej.
    stawki_lat = amortyzacja_stawki.stawki_roczne(conn, srodek_trwaly_id)
    rozklad = amortyzacja_stawki.rozklad_metody(
        metoda,
        wartosc,
        stawka,
        stawki_lat,
        rok,
        miesiac_nr,
        rejestr_regul.AMORT_DEGRESYWNA_WSPOLCZYNNIK,
        pomin=pomin,
    )

    if srodek["odpisy_przed_programem"] is not None:
        rozklad = _rozklad_po_odpisach_przed_programem(
            rozklad,
            wartosc - Decimal(srodek["odpisy_przed_programem"]),
            srodek["odpisy_przed_programem_do"],
            lambda miesiac: odpis_miesieczny(wartosc, stawki_lat.get(int(miesiac[:4]), stawka)),
            {m: Decimal(w["kwota"]) for m, w in juz_zaksiegowane.items()},
            pomin,
        )

    pozycje: list[PozycjaPlanuOdpisow] = []
    for miesiac_str, kwota_planowana in rozklad:
        wpis = juz_zaksiegowane.get(miesiac_str)
        if wpis is not None:
            pozycje.append(
                PozycjaPlanuOdpisow(
                    miesiac=miesiac_str,
                    kwota=Decimal(wpis["kwota"]),
                    zaksiegowany=True,
                    kpir_wpis_id=wpis["kpir_wpis_id"],
                )
            )
        else:
            pozycje.append(
                PozycjaPlanuOdpisow(
                    miesiac=miesiac_str,
                    kwota=kwota_planowana,
                    zaksiegowany=False,
                    kpir_wpis_id=None,
                )
            )
    # Zbycie ucina plan na miesiącu zbycia WŁĄCZNIE — art. 22h ust. 1
    # pkt 1: odpisów dokonuje się „do końca tego miesiąca, w którym [...]
    # zbyto". Reszta wartości początkowej nie amortyzuje się dalej; przy
    # odpłatnym zbyciu wychodzi z firmy jako koszt (art. 23 ust. 1 pkt 1),
    # patrz `zbadz_skladnik`.
    if srodek["data_zbycia"]:
        miesiac_zbycia = str(srodek["data_zbycia"])[:7]
        pozycje = [p for p in pozycje if p.miesiac <= miesiac_zbycia]

    return tuple(pozycje)


# --- karta składnika majątku (kartoteka środków trwałych) ---
#
# `WierszSrodkaTrwalego` opisuje składnik od strony AMORTYZACJI i to mu
# wystarcza w dziale Księgowość. Kartoteka pyta o co innego: pod jakim
# numerem inwentarzowym składnik widnieje na spisie, gdzie stoi, kto za
# niego odpowiada i jakie papiery za nim stoją. Tych danych nie było
# gdzie trzymać do migracji 0026 i nie było czym odczytać: jedyną
# funkcją zwracającą `data_nabycia` i `dokument_przyjecia` była
# `jpk.st.zbierz(conn, rok)`, która pracuje na całym roku i ODMAWIA przy
# brakach JPK_ST — czyli dla kartoteki jest bezużyteczna podwójnie.


@dataclass(frozen=True)
class WierszWykazu:
    """Jeden składnik wykazu na dzień zakończenia działalności (art. 24 ust. 3a ustawy o PIT)."""

    lp: int
    nazwa: str
    data_nabycia: date
    #: Wydatki na nabycie z kartoteki (migracja 0309), nie wartość początkowa: darowizna ma 0.
    wydatki: Decimal
    #: Część wydatków, która jest już w kosztach podatkowych: kwoty z wpisów KPiR (przy drogim samochodzie
    #: osobowym mniejsza niż suma odpisów), a dla wyposażenia cała cena.
    zaliczone_do_kosztow: Decimal
    wartosc_poczatkowa: Decimal
    metoda_amortyzacji: str
    #: Suma odpisów zaksięgowanych do dnia zakończenia włącznie (miesiąc dnia).
    suma_odpisow: Decimal


def _odmawia_wykazu_samochod_przed(
    kst: str, kategoria: str | None, data_przyjecia: date, wartosc: Decimal, dzien: date
) -> bool:
    """Czy składnik z odpisami sprzed programu blokuje wykaz. Dla samochodu osobowego kwota zaliczona do kosztów zależy
    od limitu z art. 23 ust. 1 pkt 4, którego program nie zna dla lat sprzed programu. Gdy wartość mieści się w limicie
    kategorii, koszt jest pełny i znany, więc wykaz nie odmawia. Bez kategorii program przyjmuje najniższy limit (lit. c),
    więc odmawia tylko przy wartości powyżej niego. Symbol 745 bez kategorii nie jest samochodem osobowym."""
    if not kst_slownik.jest_samochod_osobowy(kst, kategoria):
        return False
    # Klucz idzie za datą wprowadzenia (art. 30 ustawy z 2.12.2021), a wartość czytamy na dzień wykazu, najwcześniej
    # od 1.01.2026, bo reguły limitów zaczynają obowiązywać wtedy.
    klucz = klucz_limitu_kategorii(kategoria or "c", data_przyjecia)
    dzien_odczytu = max(dzien, rejestr_regul.NOWE_LIMITY_SAMOCHODU_OD)
    return wartosc > rejestr_regul.wartosc(klucz, dzien_odczytu)


def wykaz_skladnikow_na_dzien(conn: sqlite3.Connection, dzien: date) -> tuple[WierszWykazu, ...]:
    """Wykaz składników majątku na dzień `dzien` (zakończenie działalności): środki trwałe
    przyjęte do tego dnia i nie zbyte przed nim ani w tym dniu, z sumą odpisów zaksięgowanych do końca miesiąca `dzien`.
    Składniki liczone z ewidencji środków trwałych, a nie z tekstu; kolejność po dacie nabycia.

    Wyposażenie (ewidencja, art. 24 ust. 3a) też wchodzi: przyjęte do dnia wykazu i nieskreślone
    przed tym dniem. Koszt poszedł w koszty, więc odpisów nie ma, a metoda to napis wprost.

    Składnik ewidencji bez daty nabycia odmawia całym wykazem (`kpir.wykaz_brak_daty_nabycia`),
    a bez wydatków na nabycie (`kpir.wykaz_brak_wydatkow_nabycia`), bo wartość początkowa nie jest wydatkiem."""
    odpisy: dict[int, Decimal] = {}
    koszty: dict[int, Decimal] = {}
    for srodek_id, kwota, koszt in conn.execute(
        "SELECT o.srodek_trwaly_id, o.kwota, COALESCE(w.kol15_pozostale_wydatki, '0') FROM odpis_amortyzacyjny AS o "
        "LEFT JOIN kpir_wpis AS w ON w.id = o.kpir_wpis_id WHERE o.miesiac <= ?",
        (dzien.strftime("%Y-%m"),),
    ).fetchall():
        odpisy[srodek_id] = odpisy.get(srodek_id, Decimal("0")) + Decimal(kwota)
        koszty[srodek_id] = koszty.get(srodek_id, Decimal("0")) + Decimal(koszt)
    # (data nabycia, nazwa, wartość, metoda, suma odpisów, koszty podatkowe); sortowanie po dacie nabycia.
    pozycje: list[tuple[str, str, Decimal, str, Decimal, Decimal, Decimal]] = []
    # Data nabycia bywa wcześniejsza niż przyjęcie do ewidencji. Składnik bez niej (np. sprzed migracji
    # 0022) nie wchodzi do wykazu: data przyjęcia to nie data nabycia, więc program nie zgaduje.
    bez_daty: list[str] = []
    # Wydatki na nabycie to osobna dana (migracja 0309), nie wartość początkowa: darowizna ma 0.
    # Brak wpisu odmawia, a nie podstawia wartości początkowej.
    bez_wydatkow: list[str] = []
    # Samochód osobowy z odpisami sprzed programu: kwota zaliczona do kosztów zależy od limitu z tych lat, a program ich nie zna.
    samochody_przed: list[str] = []
    # Odpisy sprzed programu, których miesiące kończą się po dniu wykazu, nie są jeszcze w jego sumie. Program nie zna
    # ich kwoty na ten dzień, więc wykaz odmawia z nazwą składnika, zamiast podstawiać 0.
    przed_do_pozniej: list[str] = []
    for (srodek_id, nazwa, data_nabycia, wartosc, metoda, wydatki, przed_programem, przed_do, kst,
         kategoria, data_przyjecia, przed_zaliczone) in conn.execute(
        "SELECT id, nazwa, data_nabycia, wartosc_poczatkowa, metoda_amortyzacji, wydatki_nabycia, "
        "odpisy_przed_programem, odpisy_przed_programem_do, kst, kategoria_samochodu, data_przyjecia, "
        "odpisy_przed_programem_zaliczone "
        "FROM srodek_trwaly WHERE data_przyjecia <= ? AND (data_zbycia IS NULL OR data_zbycia > ?)",
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchall():
        if data_nabycia is None:
            bez_daty.append(nazwa)
            continue
        if wydatki is None:
            bez_wydatkow.append(nazwa)
            continue
        if przed_programem is not None and przed_do is not None and przed_do > dzien.strftime("%Y-%m"):
            przed_do_pozniej.append(nazwa)
            continue
        przed = Decimal(przed_programem) if przed_programem is not None and przed_do is not None else Decimal("0")
        koszt_przed = przed
        if przed != 0 and _odmawia_wykazu_samochod_przed(
            kst, kategoria, date.fromisoformat(data_przyjecia), Decimal(wartosc), dzien
        ):
            # Dla samochodu do kosztów wchodzi kwota zaliczona (art. 23 ust. 1 pkt 4), a nie cały odpis.
            if przed_zaliczone is None:
                samochody_przed.append(nazwa)
                continue
            koszt_przed = Decimal(przed_zaliczone)
        pozycje.append(
            (
                data_nabycia, nazwa, Decimal(wartosc), metoda,
                odpisy.get(srodek_id, Decimal("0")) + przed,
                koszty.get(srodek_id, Decimal("0")) + koszt_przed,
                Decimal(wydatki),
            )
        )
    if przed_do_pozniej:
        raise KpirError(
            "Wykaz nie może podać odpisów sprzed programu za miesiące po dniu wykazu dla składników: "
            f"{', '.join(repr(n) for n in przed_do_pozniej)}. Popraw ostatni objęty miesiąc poleceniem "
            "`srodki-trwale uzupelnij --odpisy-przed-do RRRR-MM` albo wykaz sporządź na dzień, który go obejmuje.",
            kod="kpir.wykaz_odpisy_przed_do_po_dniu",
        )
    if bez_daty:
        raise KpirError(
            "Wykaz nie może podać daty nabycia dla składników: "
            f"{', '.join(repr(n) for n in bez_daty)}. Podaj ją poleceniem `srodki-trwale uzupelnij --data-nabycia` "
            "(art. 24 ust. 3a ustawy o PIT wymaga daty nabycia, a nie daty przyjęcia do ewidencji).",
            kod="kpir.wykaz_brak_daty_nabycia",
        )
    if bez_wydatkow:
        raise KpirError(
            "Wykaz nie może podać wydatków na nabycie dla składników: "
            f"{', '.join(repr(n) for n in bez_wydatkow)}. Podaj je poleceniem `srodki-trwale uzupelnij "
            "--wydatki-nabycia` (kwota 0 dla darowizny), bo wartość początkowa nie jest wydatkiem.",
            kod="kpir.wykaz_brak_wydatkow_nabycia",
        )
    if samochody_przed:
        raise KpirError(
            "Wykaz nie może podać kwoty odpisów zaliczonej do kosztów dla samochodu osobowego z odpisami sprzed "
            f"programu: {', '.join(repr(n) for n in samochody_przed)}. Limit kosztu odpisu (art. 23 ust. 1 pkt 4 ustawy o PIT) "
            "zależy od lat, których program nie zna, więc kwoty nie zgaduje. Podaj ją poleceniem `srodki-trwale uzupelnij --odpisy-przed-zaliczone KWOTA` (pole `odpisy_przed_programem_zaliczone`), "
            "a wykaz powstanie po jej zapisaniu.",
            kod="kpir.wykaz_samochod_przed_programem",
        )
    for nazwa, data_przyjecia, cena in conn.execute(
        "SELECT nazwa, COALESCE(data_nabycia, data_przyjecia), cena_nabycia FROM wyposazenie "
        "WHERE data_przyjecia <= ? AND (data_likwidacji IS NULL OR data_likwidacji > ?)",
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchall():
        pozycje.append(
            (data_przyjecia, nazwa, Decimal(cena), _METODA_WYPOSAZENIA, Decimal("0"), Decimal(cena), Decimal(cena))
        )
    pozycje.sort(key=lambda pozycja: pozycja[0])
    return tuple(
        WierszWykazu(
            lp=lp,
            nazwa=nazwa,
            data_nabycia=date.fromisoformat(data_przyjecia),
            wydatki=wydatki,
            zaliczone_do_kosztow=koszt,
            wartosc_poczatkowa=wartosc,
            metoda_amortyzacji=metoda,
            suma_odpisow=suma,
        )
        for lp, (data_przyjecia, nazwa, wartosc, metoda, suma, koszt, wydatki) in enumerate(pozycje, start=1)
    )


#: Metoda w wykazie dla pozycji ewidencji wyposażenia: koszt jednorazowy, bez odpisów.
_METODA_WYPOSAZENIA = "wyposażenie (koszt w KPiR, bez odpisów)"


def _procent_tekst(stawka: Decimal) -> str:
    """'0.20' -> '20%'. Bez zer nieznaczących, bez zaokrąglania w dół."""
    procent = (stawka * Decimal("100")).normalize()
    return f"{procent:f}%"


@dataclass(frozen=True)
class KartaSkladnikaMajatku:
    """Pełna karta jednego składnika — wszystko, co pokazuje kartoteka.

    Kwoty i stawki są GOTOWYMI NAPISAMI, bo `gui/**` nie importuje
    `decimal` (reguła 3 testu architektury) i nie ma prawa niczego
    formatować samo. Struktury o kwotach w `Decimal` (np.
    `WierszSrodkaTrwalego`) służą działowi Księgowość, nie kartotece.

    TRZY POLA MAJĄ TYPY INNE, NIŻ PODPOWIADA EKRAN, i jest to świadome:

    * `numer_inwentarzowy` jest `str | None`, a nie `str`. Składniki
      przyjęte przed migracją 0026 numeru nie mają, bo nikt go nie
      zbierał; pusty napis udawałby numer, którego nie ma.
    * `miesiac_ostatniego_odpisu` jest `str | None`. Plan odpisów bywa
      PUSTY — gdy odpis miesięczny wychodzi zerowy albo gdy zbycie
      wypadło przed pierwszą ratą — i wtedy nie ma miesiąca ostatniej
      raty do pokazania.
    * `historia` to `tuple[sqlite3.Row, ...]`, jak w całym dzienniku;
      warstwa usług przerabia to na napisy dla GUI.
    """

    srodek_trwaly_id: int
    numer_inwentarzowy: str | None
    nazwa: str
    opis: str | None
    #: 'aktywny' albo 'zbyty' — wprost z obecności `data_zbycia`.
    status: str
    data_przyjecia: str
    data_nabycia: str | None
    metoda_amortyzacji: str
    stawka_amortyzacji_roczna_tekst: str
    kst: str
    kst_nazwa_grupy: str | None
    #: Liczba rat z planu w programie. Odpisy sprzed programu nie są ratami planu, więc nie wchodzą do tej liczby
    #: (zobacz `odpisy_przed_programem_tekst` i `odpisy_przed_programem_do`).
    okres_amortyzacji_rat: int
    odpis_miesieczny_tekst: str
    #: 'RRRR-MM' — kartoteka operuje miesiącami, bo miesiącami operuje
    #: art. 22h ust. 1 pkt 1 ustawy o PIT. Dnia rozpoczęcia amortyzacji
    #: program nie zna i nie zgaduje.
    miesiac_pierwszego_odpisu: str
    miesiac_ostatniego_odpisu: str | None
    #: Kwota odpisów z lat sprzed prowadzenia KPiR w programie, jako napis, albo `None`, gdy takich odpisów nie ma.
    odpisy_przed_programem_tekst: str | None
    #: Ostatni miesiąc (RRRR-MM), który obejmują odpisy sprzed programu, albo `None`.
    odpisy_przed_programem_do: str | None
    dokument_przyjecia: str | None
    sposob_nabycia: str | None
    lokalizacja: str | None
    miejsce_uzytkowania: str | None
    osoba_odpowiedzialna: str | None
    stan_techniczny: str | None
    numer_rejestracyjny: str | None
    numer_vin: str | None
    dokumenty_powiazane: tuple[Dokument, ...]
    historia: tuple[sqlite3.Row, ...]


def karta_skladnika(
    conn: sqlite3.Connection, srodek_trwaly_id: int
) -> KartaSkladnikaMajatku:
    """Karta jednego składnika majątku — dane kartotekowe, dokumenty,
    historia zmian.

    Podnosi `ValueError`, gdy składnika nie ma. NIE podstawia wartości
    domyślnych za brakujące dane kartotekowe: pole niewypełnione wraca
    jako `None`, a ekran pokazuje brak. Tak samo zachowuje się generator
    JPK_ST (migracja 0022) — dla ewidencji, którą się kontroluje,
    zgadnięta treść jest gorsza niż widoczna luka.
    """
    conn.row_factory = sqlite3.Row
    srodek = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if srodek is None:
        raise ValueError(f"Brak środka trwałego id={srodek_trwaly_id}")

    stawka = Decimal(srodek["stawka_amortyzacji_roczna"])
    plan = plan_odpisow(conn, srodek_trwaly_id)

    # `plan_odpisow` przestawia `row_factory`, a `Dokument` i wpisy
    # dziennika czyta się dalej tym samym połączeniem — kolejność
    # wywołań nie ma tu znaczenia, ale ustawienie jest jawne, żeby nie
    # zależeć od tego, co zostawił poprzedni odczyt.
    conn.row_factory = sqlite3.Row

    return KartaSkladnikaMajatku(
        srodek_trwaly_id=srodek["id"],
        numer_inwentarzowy=srodek["numer_inwentarzowy"],
        nazwa=srodek["nazwa"],
        opis=srodek["opis"],
        status="zbyty" if srodek["data_zbycia"] else "aktywny",
        data_przyjecia=srodek["data_przyjecia"],
        data_nabycia=srodek["data_nabycia"],
        metoda_amortyzacji=srodek["metoda_amortyzacji"],
        stawka_amortyzacji_roczna_tekst=_procent_tekst(stawka),
        kst=srodek["kst"],
        kst_nazwa_grupy=kst_slownik.nazwa_grupy(srodek["kst"]),
        okres_amortyzacji_rat=len(plan),
        odpis_miesieczny_tekst=str(_odpis_miesieczny_wiersza(conn, srodek_trwaly_id)),
        miesiac_pierwszego_odpisu=(
            plan[0].miesiac
            if srodek["metoda_amortyzacji"] == "jednorazowa" and plan
            else miesiac_pierwszego_odpisu(
                date.fromisoformat(srodek["data_przyjecia"])
            )
        ),
        miesiac_ostatniego_odpisu=plan[-1].miesiac if plan else None,
        odpisy_przed_programem_tekst=(
            None if srodek["odpisy_przed_programem"] is None
            else str(Decimal(srodek["odpisy_przed_programem"]).quantize(Decimal("0.01")))
        ),
        odpisy_przed_programem_do=srodek["odpisy_przed_programem_do"],
        dokument_przyjecia=srodek["dokument_przyjecia"],
        sposob_nabycia=srodek["sposob_nabycia"],
        lokalizacja=srodek["lokalizacja"],
        miejsce_uzytkowania=srodek["miejsce_uzytkowania"],
        osoba_odpowiedzialna=srodek["osoba_odpowiedzialna"],
        stan_techniczny=srodek["stan_techniczny"],
        numer_rejestracyjny=srodek["numer_rejestracyjny"],
        numer_vin=srodek["numer_vin"],
        dokumenty_powiazane=tuple(
            dokumenty_model.po_encji(
                conn, encja_typ="srodek_trwaly", encja_id=srodek_trwaly_id
            )
        ),
        historia=tuple(
            dziennik.wpisy_encji(
                conn, encja="srodek_trwaly", encja_id=srodek_trwaly_id
            )
        ),
    )


@dataclass(frozen=True)
class WynikKorekty:
    """Wynik `koryguj_wartosc_o_roznice_kursowa`. `srodek_id` jest ustawione, gdy wartość środka zmieniono. Przy `None`
    `powod` mówi, dlaczego program jej nie zmienił, a człowiek musi to zrobić ręcznie."""

    srodek_id: int | None
    powod: str | None


#: Zakup oznaczony jako środek trwały: flaga z rejestru VAT albo z samej faktury (bez rejestru). Faktura anulowana
#: nie jest już źródłem środka.
_ZNACZNIK_SRODKA_SQL = """
    SELECT COALESCE(r.prawo_do_odliczenia, 'brak'), r.proporcja_odliczenia
      FROM faktura_zakupu f
      LEFT JOIN rejestr_vat_zakup r ON r.faktura_zakupu_id = f.id
     WHERE f.id = ? AND COALESCE(r.srodek_trwaly, f.srodek_trwaly_bez_rejestru) = 1
       AND f.anulowany_powod IS NULL
"""


def wartosc_zakupu_jako_srodka(conn: sqlite3.Connection, faktura_zakupu_id: int) -> Decimal:
    """Minimalna wartość początkowa środka z tej faktury: netto plus VAT
    nieodliczony (art. 22g ust. 3 PIT), liczony z rejestru VAT tak samo jak
    skrzynka. Wartość środka może być wyższa (koszty dodatkowe, art. 22g ust. 1),
    niższa nie."""
    wiersz = conn.execute(_ZNACZNIK_SRODKA_SQL, (faktura_zakupu_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} nie jest oznaczona jako środek trwały "
            "ani w rejestrze VAT, ani na fakturze bez rejestru, więc nie ma do czego przypisać środka.",
            kod="kpir.srodek_bez_faktury",
        )
    # Import w funkcji: `rejestr_vat.model` sięga z powrotem do pakietu KPiR (cykl importów).
    from eliczydlo.rejestr_vat import model as rv_model

    prawo, proporcja = wiersz
    netto, vat = rv_model.netto_i_vat_zakupu_pln(conn, faktura_zakupu_id)
    # Zaksięgowane korekty tego środka wchodzą do jego wartości i VAT (nie są osobnym środkiem).
    netto_korekt, vat_korekt = rv_model.korekty_srodka_w_zlotych(conn, faktura_zakupu_id)
    netto += netto_korekt
    vat += vat_korekt
    return netto + rv_model.vat_nieodliczony(vat, prawo, Decimal(proporcja) if proporcja is not None else None)


def koryguj_wartosc_o_roznice_kursowa(
    conn: sqlite3.Connection, *, faktura_zakupu_id: int, kwota: Decimal, data_zdarzenia: date
) -> WynikKorekty:
    """Dolicza różnicę kursową zapłaty przed przyjęciem środka do jego wartości początkowej (art. 22g ust. 5 PIT).

    Koryguje tylko wtedy, gdy faktura jest oznaczona jako środek trwały, z tej faktury jest dokładnie jeden środek,
    bez odpisów w ewidencji, a jego wartość równa się wartości z faktury plus korekty już zapisane w wierszach różnic.
    Wtedy zapisuje nową wartość i wpis w dzienniku z wartością przed i po. W pozostałych przypadkach nic nie zmienia
    i zwraca powód, dla którego człowiek musi dolić kwotę ręcznie. Wartość jest tekstem w bazie, więc liczy się w `Decimal`.
    """
    if conn.execute(_ZNACZNIK_SRODKA_SQL, (faktura_zakupu_id,)).fetchone() is None:
        return WynikKorekty(
            None, "faktura nie jest oznaczona jako środek trwały, więc program nie zmienia wartości początkowej"
        )
    srodki = conn.execute(
        "SELECT id, wartosc_poczatkowa FROM srodek_trwaly WHERE faktura_zakupu_id = ? ORDER BY id",
        (faktura_zakupu_id,),
    ).fetchall()
    if not srodki:
        return WynikKorekty(None, "z tej faktury nie ma jeszcze środka trwałego")
    if len(srodki) > 1:
        return WynikKorekty(None, "z tej faktury jest więcej niż jeden środek trwały, a korekta idzie tylko do jednego")
    srodek_id, wartosc_txt = srodki[0]
    if _ma_odpisy(conn, srodek_id):
        return WynikKorekty(None, "środek ma już odpisy amortyzacyjne, więc korektę trzeba zrobić ręcznie")
    doliczone = sum(
        (Decimal(korekta) for (korekta,) in conn.execute(
            "SELECT korekta_srodka FROM roznica_kursowa WHERE korekta_srodka_id = ?", (srodek_id,)
        )),
        Decimal("0"),
    )
    wartosc = Decimal(wartosc_txt)
    z_faktury = wartosc_zakupu_jako_srodka(conn, faktura_zakupu_id) + doliczone
    if wartosc != z_faktury:
        return WynikKorekty(
            None,
            f"wartość początkowa środka {formatuj_kwote(wartosc)} zł różni się od faktury "
            f"({formatuj_kwote(z_faktury)} zł), więc program jej nie zmienia",
        )
    _zapisz_wartosc(
        conn,
        srodek_id,
        wartosc_txt,
        wartosc + kwota,
        kwota,
        operacja="srodek_korekta_roznicy_kursowej",
        data_zdarzenia=data_zdarzenia,
    )
    return WynikKorekty(srodek_id, None)


def zdejmij_korekte_roznicy_kursowej(conn: sqlite3.Connection, *, srodek_id: int, kwota: Decimal) -> None:
    """Zdejmuje z wartości środka kwotę korekty zapisaną w wierszu różnicy: przy cofnięciu, poprawce i wycofaniu
    dostawy. Środek z odpisami odmawia przed zapisem, bo odpisy liczyły się już od wartości z korektą."""
    if _ma_odpisy(conn, srodek_id):
        raise BankError(
            "Środek ma już odpisy amortyzacyjne, więc korekta wartości z różnicy kursowej nie zdejmie się po cichu. "
            "Wartość trzeba zmienić ręcznie. Nic nie zmieniono.",
            kod="bank.roznica_srodek_z_odpisami",
        )
    wartosc_txt = conn.execute("SELECT wartosc_poczatkowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0]
    _zapisz_wartosc(
        conn,
        srodek_id,
        wartosc_txt,
        Decimal(wartosc_txt) - kwota,
        -kwota,
        operacja="srodek_korekta_roznicy_kursowej_zdjeta",
        data_zdarzenia=None,
    )


def _ma_odpisy(conn: sqlite3.Connection, srodek_id: int) -> bool:
    return (
        conn.execute("SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? LIMIT 1", (srodek_id,)).fetchone()
        is not None
    )


def _zapisz_wartosc(
    conn: sqlite3.Connection,
    srodek_id: int,
    przed: str,
    po: Decimal,
    kwota: Decimal,
    *,
    operacja: str,
    data_zdarzenia: date | None,
) -> None:
    """Ustawia wartość początkową środka i wpis w dzienniku: wartość przed, po i kwota różnicy kursowej."""
    conn.execute("UPDATE srodek_trwaly SET wartosc_poczatkowa = ? WHERE id = ?", (str(po), srodek_id))
    dziennik.zapisz(
        conn,
        operacja=operacja,
        encja="srodek_trwaly",
        encja_id=srodek_id,
        dane_przed={"wartosc_poczatkowa": przed},
        dane_po={
            "wartosc_poczatkowa": str(po),
            "roznica_kursowa_kwota": str(kwota),
            "data_zdarzenia": None if data_zdarzenia is None else data_zdarzenia.isoformat(),
        },
    )
