"""Odczyt rejestrów korespondencji z organem: pełnomocnictwa, interpretacje indywidualne,
pisma z terminami i informacje MDR.

Baza przechowuje tylko to, co wpisał człowiek. Daty końca terminu, doręczenia i zachowania
terminu liczy się tu z reguł `podatki.ordynacja_terminy`, więc zmiana przepisu nie wymaga
zmiany danych.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki import ordynacja_terminy as reguly

RODZAJE_PELNOMOCNICTWA: dict[str, str] = {
    "ogolne": "pełnomocnictwo ogólne (PPO-1, DU/2026/1220)",
    "szczegolne": "pełnomocnictwo szczególne (PPS-1, DU/2026/1275); do doręczeń osobny wzór PPD-1",
    "ksef": "pełnomocnik w KSeF",
}

SPOSOBY_OD_ORGANU: dict[str, str] = {
    "bezposrednio": "doręczone osobiście albo za pokwitowaniem",
    "awizo": "zawiadomienie w skrzynce, pismo w placówce lub urzędzie gminy (art. 150 Ordynacji)",
    "e_doreczenie": "adres do doręczeń elektronicznych (art. 144a Ordynacji)",
    "e_us": "konto w e-Urzędzie Skarbowym (art. 144 § 1a Ordynacji)",
}

#: Art. 168 § 1 Ordynacji: podanie na piśmie albo ustnie do protokołu, a utrwalone elektronicznie
#: na adres do doręczeń albo przez konto w systemie organu. Termin zachowuje tylko e-doręczenie
#: z dowodem otrzymania (art. 12 § 6 pkt 1) i nadanie w placówce (pkt 2); przy złożeniu w urzędzie
#: i na konto e-US przepis nie wymienia wprost, więc liczy się data złożenia przed upływem terminu.
SPOSOBY_DO_ORGANU: dict[str, str] = {
    "placowka": "nadane w placówce operatora wyznaczonego (art. 12 § 6 pkt 2)",
    "e_doreczenie": "wysłane na adres do doręczeń elektronicznych z dowodem otrzymania (art. 12 § 6 pkt 1)",
    "e_us": "złożone przez konto w systemie organu, e-Urząd Skarbowy (art. 168 § 1)",
    "urzad": "złożone w urzędzie na piśmie albo ustnie do protokołu (art. 168 § 1)",
}

PODSTAWY_KORZYSTAJACEGO: dict[str, str] = {
    "promotor_nie_wystepuje": "promotor nie występuje (art. 86c § 1 pkt 1)",
    "nie_poinformowany": "korzystający nie został poinformowany przez promotora (art. 86c § 1 pkt 2)",
    "poinformowany_o_obowiazku": "promotor poinformował o obowiązku przekazania (art. 86c § 1 pkt 3)",
}

ROZLICZENIA: tuple[str, ...] = ("roczne", "kwartalne", "miesieczne")

#: Zamknięcia wniosku o interpretację bez doręczenia (art. 14g § 1 i odpowiednio art. 14b, 14o).
# Zamknięcie wniosku bez doręczenia interpretacji. Etykiety widzi okno i strona, klucze zapisuje usługa.
ZAMKNIECIA_OPIS: dict[str, str] = {
    "bez_rozpatrzenia": "bez rozpatrzenia (art. 14g § 1)",
    "odmowa_wszczecia": "odmowa wszczęcia",
    "wycofany": "wycofany przez wnioskodawcę",
    "przyjeta_milczaca": "przyjęta interpretacja milcząca (art. 14o)",
}
ZAMKNIECIA_INTERPRETACJI: tuple[str, ...] = tuple(ZAMKNIECIA_OPIS)

#: Opis stanu wydania interpretacji. Okno, strona i CLI biorą go stąd, bez własnych kopii.
OPIS_STANU_WYDANIA: dict[str, str] = {
    reguly.WYDANA_W_TERMINIE: "wydana w terminie",
    reguly.WYDANA_PO_TERMINIE: "wydana po terminie",
    reguly.BRAK_WYDANIA: "brak daty wydania i doręczenia, nie wiadomo, czy wydano",
    reguly.NIEZNANE: "doręczona po terminie, brak daty wydania (nie wiadomo, czy w terminie)",
}


@dataclass(frozen=True)
class Pelnomocnictwo:
    id: int
    rodzaj: str
    pelnomocnik: str
    zakres: str
    data_od: date
    data_do: date | None
    data_odwolania: date | None
    numer_crpo: str | None
    uniewazniono: date | None
    powod_uniewazniania: str | None


@dataclass(frozen=True)
class Interpretacja:
    id: int
    znak: str
    zakres: str
    data_zlozenia: date
    dni_wylaczone: int
    data_wydania: date | None
    data_doreczenia: date | None
    data_zmiany: date | None
    rozliczenie: str | None
    zamkniecie: str | None
    data_zamkniecia: date | None
    #: Koniec terminu z art. 14d § 1 (z wyłączeniami z art. 139 § 4 i przesunięciem z art. 12).
    termin_wydania: date
    #: Stan wydania wobec terminu: `reguly.WYDANA_W_TERMINIE`, `WYDANA_PO_TERMINIE`, `BRAK_WYDANIA`
    #: albo `NIEZNANE` (doręczono po terminie, a daty wydania nie wpisano).
    stan_wydania: str
    #: Pierwszy dzień interpretacji milczącej (art. 14o), `None` gdy milczenia nie ma albo nie wiadomo.
    milczaca_od: date | None
    #: Termin wpłaty opłaty 40 zł (art. 14f § 1).
    oplata_do: date
    #: Koniec okresu ochrony po zmianie (art. 14m § 2), `None` bez zmiany interpretacji.
    ochrona_do: date | None
    uniewazniono: date | None
    powod_uniewazniania: str | None


@dataclass(frozen=True)
class Pismo:
    id: int
    kierunek: str
    organ: str
    znak: str
    sposob: str
    data_zdarzenia: date
    data_odebrania: date | None
    dowod_otrzymania: date | None
    termin_rodzaj: str | None
    termin_liczba: int | None
    odpowiedz_na: int | None
    #: Data doręczenia pisma od organu (art. 150 § 4, art. 144a, e-US). `None` dla pisma do organu.
    doreczenie: date | None
    #: Doręczenie zastępcze (awizo, e-US, e-doręczenia) bez wpisanej daty odbioru: termin liczy się od tej daty.
    doreczenie_zastepcze: bool
    #: Koniec terminu do wykonania czynności. Dla pisma do organu termin z wezwania, na które odpowiada.
    termin_koniec: date | None
    #: Czy pismo do organu zachowało termin (art. 12 § 6, art. 168 § 1). `None`, gdy nie ma terminu.
    zachowany: bool | None
    uniewazniono: date | None
    powod_uniewazniania: str | None
    zalatwione: date | None
    powod_zalatwienia: str | None


@dataclass(frozen=True)
class Mdr:
    id: int
    rodzaj: str
    rola: str | None
    podstawa: str | None
    data_zdarzenia: date | None
    rok: int | None
    koniec_okresu: date | None
    nsp: str | None
    korzysc: str | None
    przekazano: date | None
    #: Data otrzymania informacji o obowiązku (art. 86c § 1 pkt 3 i § 5); `None` poza tym przypadkiem.
    otrzymano: date | None
    #: Koniec terminu przekazania informacji (art. 86b, 86c, 86j Ordynacji). `None`, gdy korzystający
    #: poinformowany po terminie nie ma jeszcze daty otrzymania: program jej nie zgaduje.
    termin: date | None
    uniewazniono: date | None
    powod_uniewazniania: str | None


def _d(tekst: str | None) -> date | None:
    return date.fromisoformat(tekst) if tekst else None


def lista_pelnomocnictw(conn: sqlite3.Connection) -> list[Pelnomocnictwo]:
    wiersze = conn.execute(
        "SELECT id, rodzaj, pelnomocnik, zakres, data_od, data_do, data_odwolania, numer_crpo, "
        "uniewazniono, powod_uniewazniania FROM pelnomocnictwo ORDER BY data_od, id"
    ).fetchall()
    return [
        Pelnomocnictwo(
            id=w[0], rodzaj=w[1], pelnomocnik=w[2], zakres=w[3], data_od=date.fromisoformat(w[4]),
            data_do=_d(w[5]), data_odwolania=_d(w[6]), numer_crpo=w[7],
            uniewazniono=_d(w[8]), powod_uniewazniania=w[9],
        )
        for w in wiersze
    ]


def koniec_roku_dla(conn: sqlite3.Connection, ksiegi_handlowe: bool, dzien: date) -> date | None:
    """Koniec roku podatkowego, w którym wypada `dzien` (art. 14m § 2 pkt 1 Ordynacji). Osoba fizyczna prowadząca
    KPiR ma rok kalendarzowy. Podatnik z księgami rachunkowymi ma rok podatkowy spółki, czyli okres obrotowy obejmujący
    dzień (art. 8 ust. 1 CIT). `None`, gdy takiego okresu nie ma: program nie zgaduje końca roku."""
    if not ksiegi_handlowe:
        return date(dzien.year, 12, 31)
    okres = ksiegi_model.okres_dla_daty(conn, dzien)
    return None if okres is None else okres.data_do


def ochrona_nieustalona(i: Interpretacja) -> bool:
    """Zmiana jest wpisana, wpis ważny, a koniec ochrony nie da się policzyć (brak okresu obrotowego)."""
    return i.data_zmiany is not None and i.uniewazniono is None and i.ochrona_do is None


def opis_ochrony(i: Interpretacja) -> str:
    """Kolumna „ochrona do”: data, „nie ustalono” gdy brak okresu obrotowego, inaczej „bez zmiany”."""
    if i.ochrona_do is not None:
        return i.ochrona_do.isoformat()
    return "nie ustalono" if ochrona_nieustalona(i) else "bez zmiany"


def lista_interpretacji(conn: sqlite3.Connection, ksiegi_handlowe: bool) -> list[Interpretacja]:
    wiersze = conn.execute(
        "SELECT id, znak, zakres, data_zlozenia, dni_wylaczone, data_wydania, data_doreczenia, data_zmiany, "
        "rozliczenie, zamkniecie, data_zamkniecia, uniewazniono, powod_uniewazniania "
        "FROM interpretacja_indywidualna ORDER BY data_zlozenia, id"
    ).fetchall()
    wyniki: list[Interpretacja] = []
    for w in wiersze:
        zlozenie = date.fromisoformat(w[3])
        termin = reguly.termin_wydania_interpretacji(zlozenie, w[4])
        stan = reguly.stan_wydania_interpretacji(termin, _d(w[5]), _d(w[6]))
        zmiana = _d(w[7])
        # Wpis unieważniony nie wywołuje skutków: ani milczenia, ani ochrony po zmianie.
        unieważniony = w[11] is not None
        ochrona = None
        if not unieważniony and zmiana is not None:
            koniec_roku = koniec_roku_dla(conn, ksiegi_handlowe, zmiana) if w[8] == "roczne" else None
            ochrona = reguly.koniec_ochrony_interpretacji(zmiana, w[8], koniec_roku)
        wyniki.append(
            Interpretacja(
                id=w[0], znak=w[1], zakres=w[2], data_zlozenia=zlozenie, dni_wylaczone=w[4],
                data_wydania=_d(w[5]), data_doreczenia=_d(w[6]), data_zmiany=zmiana, rozliczenie=w[8],
                zamkniecie=w[9], data_zamkniecia=_d(w[10]),
                termin_wydania=termin,
                stan_wydania=stan,
                milczaca_od=None if unieważniony else reguly.interpretacja_milczaca_od(stan, termin, w[9]),
                oplata_do=reguly.oplata_interpretacji_do(zlozenie),
                ochrona_do=ochrona,
                uniewazniono=_d(w[11]),
                powod_uniewazniania=w[12],
            )
        )
    return wyniki


def opis_uniewaznienia(uniewazniono: date | None, powod: str | None) -> str:
    """Kolumna „unieważnienie”: „—”, gdy wpis jest ważny. Wpis unieważniony zostaje na liście z data i powodem."""
    if uniewazniono is None:
        return "—"
    return f"unieważniono {uniewazniono.isoformat()}: {powod or ''}"


def pelnomocnictwo_dziala(p: Pelnomocnictwo, dzisiaj: date) -> bool:
    """Czy pełnomocnictwo działa dziś: nie unieważnione, nie odwołane i nie po końcu."""
    return p.uniewazniono is None and reguly.pelnomocnictwo_aktywne(
        p.data_od, p.data_do, p.data_odwolania, dzisiaj
    )


def opis_stanu_interpretacji(i: Interpretacja) -> str:
    """Stan wniosku do pokazania w tabeli: unieważnienie, zamknięcie, gdy jest, inaczej stan wydania."""
    if i.uniewazniono is not None:
        return f"unieważniony {i.uniewazniono.isoformat()}"
    if i.zamkniecie is not None:
        data = f" z dnia {i.data_zamkniecia.isoformat()}" if i.data_zamkniecia else ""
        return f"zamknięty: {ZAMKNIECIA_OPIS[i.zamkniecie]}{data}"
    return OPIS_STANU_WYDANIA[i.stan_wydania]


def milczenie_nieustalone(i: Interpretacja) -> bool:
    """Brak wydania albo doręczenia po terminie i brak zamknięcia: program nie wie, czy milczenie obowiązuje."""
    return (
        i.milczaca_od is None and i.zamkniecie is None and i.uniewazniono is None
        and i.stan_wydania in (reguly.BRAK_WYDANIA, reguly.NIEZNANE)
    )


def opis_milczenia(i: Interpretacja) -> str:
    """Kolumna „milcząca od”: data, „nie ustalono” przy braku wiedzy, inaczej „nie dotyczy”."""
    if i.milczaca_od is not None:
        return i.milczaca_od.isoformat()
    return "nie ustalono" if milczenie_nieustalone(i) else "nie dotyczy"


_SPOSOBY_ZASTEPCZE = frozenset({"awizo", "e_us", "e_doreczenie"})


def lista_pism(conn: sqlite3.Connection) -> list[Pismo]:
    wiersze = conn.execute(
        "SELECT id, kierunek, organ, znak, sposob, data_zdarzenia, data_odebrania, dowod_otrzymania, "
        "termin_rodzaj, termin_liczba, odpowiedz_na, uniewazniono, powod_uniewazniania, zalatwione, "
        "powod_zalatwienia FROM pismo_organu ORDER BY data_zdarzenia, id"
    ).fetchall()
    # Pismo do organu bierze termin z wezwania. Wezwanie to pismo od organu z terminem.
    terminy: dict[int, date] = {}
    doreczenia: dict[int, date] = {}
    for w in wiersze:
        if w[1] != "od_organu":
            continue
        doreczenie = doreczenie_pisma_od_organu(w[4], date.fromisoformat(w[5]), _d(w[6]))
        doreczenia[w[0]] = doreczenie
        if w[8] is not None:
            terminy[w[0]] = reguly.termin_pisma(doreczenie, w[8], w[9])
    wyniki: list[Pismo] = []
    for w in wiersze:
        zdarzenie = date.fromisoformat(w[5])
        uniewazniono = _d(w[11])
        zalatwione = _d(w[13])
        if w[1] == "od_organu":
            termin = terminy.get(w[0])
            wyniki.append(
                Pismo(
                    id=w[0], kierunek=w[1], organ=w[2], znak=w[3], sposob=w[4], data_zdarzenia=zdarzenie,
                    data_odebrania=_d(w[6]), dowod_otrzymania=None, termin_rodzaj=w[8], termin_liczba=w[9],
                    odpowiedz_na=None, doreczenie=doreczenia[w[0]], termin_koniec=termin, zachowany=None,
                    doreczenie_zastepcze=w[4] in _SPOSOBY_ZASTEPCZE and _d(w[6]) is None,
                    uniewazniono=uniewazniono, powod_uniewazniania=w[12], zalatwione=zalatwione,
                    powod_zalatwienia=w[14],
                )
            )
            continue
        termin = terminy.get(w[10])
        zachowany = None
        if termin is not None:
            zachowany = zachowany_w_terminie(w[4], termin, zdarzenie, _d(w[7]))
        wyniki.append(
            Pismo(
                id=w[0], kierunek=w[1], organ=w[2], znak=w[3], sposob=w[4], data_zdarzenia=zdarzenie,
                data_odebrania=None, dowod_otrzymania=_d(w[7]), termin_rodzaj=None, termin_liczba=None,
                odpowiedz_na=w[10], doreczenie=None, doreczenie_zastepcze=False, termin_koniec=termin,
                zachowany=zachowany,
                uniewazniono=uniewazniono, powod_uniewazniania=w[12], zalatwione=zalatwione,
                powod_zalatwienia=w[14],
            )
        )
    return wyniki


def zachowany_w_terminie(sposob: str, termin_koniec: date, data_zlozenia: date, dowod: date | None) -> bool:
    """Czy odpowiedź do organu zachowała termin. E-doręczenie zachowuje go tylko z dowodem otrzymania
    (art. 12 § 6 pkt 1); pozostałe sposoby liczą się z datą nadania albo złożenia (art. 12 § 6 pkt 2)."""
    if sposob == "e_doreczenie" and dowod is None:
        return False
    return reguly.termin_zachowany(termin_koniec, data_zlozenia)


def doreczenie_pisma_od_organu(sposob: str, zdarzenie: date, odebranie: date | None) -> date:
    """Data doręczenia pisma od organu wg sposobu doręczenia (awizo, e-US, e-doręczenia, bezpośrednio)."""
    if sposob == "awizo":
        return reguly.doreczenie_awizo(zdarzenie, odebranie)
    if sposob == "e_us":
        return reguly.doreczenie_e_us(zdarzenie, odebranie)
    if sposob == "e_doreczenie":
        return reguly.doreczenie_e_doreczenia(zdarzenie, odebranie)
    return zdarzenie


def termin_mdr(
    rodzaj: str, podstawa: str | None, data_zdarzenia: date | None, koniec_okresu: date | None,
    otrzymano: date | None,
) -> date | None:
    """Koniec terminu informacji MDR. Stosowanie od końca okresu (MDR-3). Schemat: 30 dni od zdarzenia (art. 86c
    § 1). Korzystający poinformowany o obowiązku po upływie tego terminu (art. 86c § 5) ma 14 dni od otrzymania.
    Gdy takiego wpisu nie ma daty otrzymania, zwraca `None`: program nie zgaduje terminu.
    Termin z § 5 wchodzi tylko, gdy jest późniejszy niż z § 1 (informacja dotarła po jego upływie)."""
    if rodzaj != "schemat":
        assert koniec_okresu is not None, "stosowanie ma koniec okresu (CHECK migracji 0242)"
        return reguly.termin_mdr_stosowania(koniec_okresu)
    assert data_zdarzenia is not None, "schemat ma datę zdarzenia (CHECK migracji 0242)"
    termin_pierwszy = reguly.termin_mdr_schemat(data_zdarzenia)
    if podstawa != "poinformowany_o_obowiazku":
        return termin_pierwszy
    if otrzymano is None:
        return None
    return max(termin_pierwszy, reguly.termin_mdr_schemat_po_informacji(otrzymano))


def lista_mdr(conn: sqlite3.Connection) -> list[Mdr]:
    wiersze = conn.execute(
        "SELECT id, rodzaj, rola, podstawa, data_zdarzenia, rok, koniec_okresu, nsp, korzysc, przekazano, "
        "uniewazniono, powod_uniewazniania, otrzymano FROM mdr_informacja ORDER BY id"
    ).fetchall()
    wyniki: list[Mdr] = []
    for w in wiersze:
        wyniki.append(
            Mdr(
                id=w[0], rodzaj=w[1], rola=w[2], podstawa=w[3], data_zdarzenia=_d(w[4]), rok=w[5],
                koniec_okresu=_d(w[6]), nsp=w[7], korzysc=w[8], przekazano=_d(w[9]),
                uniewazniono=_d(w[10]), powod_uniewazniania=w[11], otrzymano=_d(w[12]),
                termin=termin_mdr(w[1], w[3], _d(w[4]), _d(w[6]), _d(w[12])),
            )
        )
    return wyniki
