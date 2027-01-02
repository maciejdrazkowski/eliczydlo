"""Ekran „Zagraniczne jednostki kontrolowane” w menu CIT: lista roku, zapis, cofnięcie i termin rejestru.

Ekran niczego nie liczy. Listę liczy `cit.cfc`, odsyłacz „Cofnij” przy wierszu układa ta sama operacja, a zapis
idzie przez `cit.cfc_zapisz`. Termin rejestru pokazuje podgląd z wartości formularza, jak zgłoszenie do ZUS.
Operacje mają warunek spółki w `dostepnosc`, więc ekran nie ma własnego.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.moduly.cit.dane_cfc import PokazCfc
from eliczydlo.operacje.deklaracja import Menu, WynikKarta
from eliczydlo.operacje.wejscie_danych import FormyDaty, z_tekstow
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.ekrany import Ekran, WidokEkranu

if TYPE_CHECKING:
    from eliczydlo.operacje.rejestr import OperacjaRejestru
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Formularz, Komunikat, Tabela

ADRES = "/cit/cfc"
OPERACJA_LISTY = "cit.cfc"
OPERACJA_ZAPISU = "cit.cfc_zapisz"
OPERACJA_TERMINU = "cit.cfc_termin_rejestrow"
# Ciągłość jednostki między latami to nazwa i kraj. Program nie łączy zmienionej nazwy z poprzednią jednostką.
_UWAGA_CIAGLOSCI = (
    "Jednostka łączy się z poprzednim rokiem po nazwie i kraju. Po zmianie nazwy program nie uznaje wcześniejszych lat, "
    "więc przy punkcie 4 liczy 8 % aktywów, a sam tego nie sprawdza."
)


@dataclass(frozen=True, slots=True)
class EkranCfc:
    # Dane szablonu `ekrany/cit_cfc.html`; `baza.html` czyta `komunikat`
    tytul: str
    zdanie: str
    dzien: Formularz
    tabela: Tabela
    uwagi: tuple[str, ...]
    zapisz: Formularz
    termin: Formularz
    termin_zdanie: str | None
    termin_odmowa: Komunikat | None
    komunikat: Komunikat | None


def _termin(k: Kontekst, op: OperacjaRejestru, teksty: dict[str, str]) -> tuple[str | None, Komunikat | None]:
    # Odmowa przy złej dacie wraca jako komunikat przy podglądzie, a nie zamiast całego ekranu
    from eliczydlo.strona.przeklad import komunikat_z_odmowy

    if not teksty.get("otrzymano", "").strip():
        return None, None
    polecenie = z_tekstow(op, {"otrzymano": teksty["otrzymano"]}, {}, FormyDaty.KALENDARZ)
    if isinstance(polecenie, tuple):
        return None, komunikat_z_odmowy(polecenie[0])
    try:
        wynik = op.wykonaj(k, polecenie)
    except Odmowa as odmowa:
        return None, komunikat_z_odmowy(odmowa.opis())
    if not isinstance(op.wynik, WynikKarta):
        raise ValueError(f"Operacja {op.klucz} nie ma wyniku jako karty.")
    return op.wynik.zdanie(wynik), None


def _widok(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import dzien_formularza, formularz_operacji, tabela_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op_listy = stan.rejestr.operacja(OPERACJA_LISTY)
    wartosci = dict(stan.wartosci)
    # Lista liczy się z dnia w polu formularza, a brak wpisu daje dzisiejszy dzień
    wynik = op_listy.wykonaj(k, PokazCfc(dzien=dzien_formularza(k, op_listy, wartosci)))

    zapisz = formularz_operacji(k, stan.rejestr.operacja(OPERACJA_ZAPISU), stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        zapisz, komunikat = formularz_z_odmowa(zapisz, stan.odmowy)

    op_terminu = stan.rejestr.operacja(OPERACJA_TERMINU)
    termin_zdanie, termin_odmowa = _termin(k, op_terminu, wartosci)
    return WidokEkranu(
        szablon="ekrany/cit_cfc.html",
        dane=EkranCfc(
            tytul=op_listy.nazwa,
            zdanie=op_listy.opis,
            dzien=formularz_operacji(k, op_listy, stan),
            tabela=tabela_operacji(op_listy, wynik, stan.parametry, stan.rejestr),
            uwagi=(_UWAGA_CIAGLOSCI,),
            zapisz=zapisz,
            termin=formularz_operacji(k, op_terminu, stan),
            termin_zdanie=termin_zdanie,
            termin_odmowa=termin_odmowa,
            komunikat=komunikat,
        ),
    )


EKRAN = Ekran(
    adres=ADRES,
    nazwa="Zagraniczne jednostki kontrolowane",
    operacje=(OPERACJA_LISTY, OPERACJA_ZAPISU, OPERACJA_TERMINU),
    widok=_widok,
    menu=Menu("CIT", 32),
)
