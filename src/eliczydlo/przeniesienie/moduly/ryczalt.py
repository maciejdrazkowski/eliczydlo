"""Przeniesienie ewidencji przychodów ryczałtu z modułu ryczalt.

Stara tabela `ryczalt_przychod` trzyma wpisy i korekty w jednym rodzaju wiersza. Korekta wskazuje wpis przez
`korygowany_id`, a `zdjeto_z_id` wskazuje wpis, z którego zdjęto kwotę. Nowa tabela rozdziela to na
`koryguje_id` i `dotyczy_id`, a kwotę trzyma w groszach ze znakiem.

Każdy wiersz zachowuje numer starej bazy. Korekta cała, pierwsza, z tą samą datą co wpis i bez `zdjeto_z_id`
jest stornem. Każda inna korekta jest poprawką, bo storno w nowej bazie nie może wskazywać `dotyczy_id`.
Poprawka bez `zdjeto_z_id` dostaje znacznik w `uwagi`, żeby odtworzenie nie wzięło wskazania na wpis
korygowany za prawdziwe zdjęcie. Przenoszenia storna nie robi `przenies_zapis`, bo rozpoznaje storno
tylko po kwocie i przyjmuje jedną korektę na wpis.

Najem prywatny bez wartości w punkcie 4 pyta użytkownika, bo od wyboru zależy, na którym przychodzie liczy się
wpis. Poza punktem 4 pusty najem oznacza działalność.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.budowa import CO_DALEJ_OBCY_PODMIOT
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, id_sprawy
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import ZlaWartosc, wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA = "ryczalt_przychod"
TABELA_PODMIOTU = "podmiot"
RODZAJ_PRZYCHODU = "przychod"
POWOD_KOREKTY = "Korekta ze starego programu."
# Stara baza nie zapisywała zdjęcia przy korekcie, więc znacznik zostaje w `uwagi`. Bez niego odtworzenie
# nie odróżniłoby pustego `zdjeto_z_id` od wskazania na wpis korygowany.
ZNACZNIK_BRAK_ZDJECIA = "[zdjeto_z_id: brak]"
PUNKT_NAJEMU = "4"
PUNKTY = frozenset(("1", "1b", "2", "2a", "2b", "3", "4", "5", "6", "7", "zbycie_praw"))
KOD_NAJEMU = "ryczalt.najem_nieustalony"
WYBORY_NAJEMU = ("dzialalnosc", "najem_prywatny")
OPIS_NAJEMU = (
    "Wpis z punktu 4 nie mówi w starym programie, czy to najem prywatny, czy działalność. "
    "Od wyboru zależy, na którym przychodzie liczy się wpis."
)
CO_DALEJ_WISZACE = (
    "Rozstrzygnij sprawę wpisu albo popraw go w starym programie, a potem ponów przeniesienie. "
    "Stary plik zostaje bez zmian."
)


@dataclass(frozen=True, slots=True)
class _Pozycja:
    """Kolumny jednej pozycji po czytaniu. `przyjeta` to sprawa, której wybór zapisano jako różnicę najmu."""

    wspolne: dict[str, SqlWartosc]
    kwota_gr: int
    data_uzyskania: date
    zdjeto: int | None
    przyjeta: str | None


def ewidencja(z: Zrodlo, c: Cel) -> None:
    podmiot = _entity_id_podmiotu(z)
    wiersze = sorted(z.wiersze(TABELA), key=lambda w: _nr(w["id"]))
    # Wpisy idą przed korektami, bo korekta wskazuje wpis, a storno wymaga, żeby wpis już był w tabeli.
    wpisy: dict[int, _Pozycja] = {}
    for w in wiersze:
        if w["korygowany_id"] is not None:
            continue
        nr = _nr(w["id"])
        zrodla = (Pochodzenie(TABELA, str(nr)),)
        with wiersz_starej(c, TABELA, w["id"]):
            pozycja = _czytaj(c, zrodla, w, podmiot)
            if pozycja is not None:
                wpisy[nr] = pozycja
                _zapisz(
                    c,
                    zrodla,
                    nr,
                    {**pozycja.wspolne, "rodzaj_wpisu": RODZAJ_PRZYCHODU, "rodzaj_zapisu": "pierwotny"},
                    pozycja.przyjeta,
                )
    # Pierwsza korekta wpisu to ta z najmniejszym numerem, także gdy później okaże się odrzucona.
    pierwsze: dict[int, int] = {}
    for w in wiersze:
        if w["korygowany_id"] is not None:
            pierwsze.setdefault(_nr(w["korygowany_id"]), _nr(w["id"]))
    for w in wiersze:
        if w["korygowany_id"] is None:
            continue
        nr = _nr(w["id"])
        korygowany = _nr(w["korygowany_id"])
        zrodla = (Pochodzenie(TABELA, str(nr)),)
        wpis = wpisy.get(korygowany)
        if wpis is None:
            c.odmowa(
                "przeniesienie.wiszace_wskazanie",
                zrodla,
                f"Korekta nr {nr} wskazuje wpis nr {korygowany}, który nie przeszedł do nowej bazy.",
                CO_DALEJ_WISZACE,
            )
            continue
        with wiersz_starej(c, TABELA, w["id"]):
            pozycja = _czytaj(c, zrodla, w, podmiot)
            if pozycja is not None:
                wiersz = _korekta(pozycja, wpis, korygowany, pierwsze[korygowany] == nr)
                _zapisz(c, zrodla, nr, wiersz, pozycja.przyjeta)


def _czytaj(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    w: Mapping[str, object],
    podmiot: str | None,
) -> _Pozycja | None:
    """Kolumny pozycji albo `None`, gdy pozycja nie przechodzi: odmowa albo sprawa czeka na wybór.

    Zła wartość rzuca `ZlaWartosc`, którą łapie `wiersz_starej` i zamienia w odmowę tej pozycji."""
    entity = odczyt.tekst(w["entity_id"])
    if entity and entity != podmiot:
        c.odmowa(
            "przeniesienie.obcy_podmiot",
            zrodla,
            "Wpis należy do innego podmiotu niż ten przenoszony.",
            CO_DALEJ_OBCY_PODMIOT,
        )
        return None
    korekta = w["korygowany_id"] is not None
    data_wpisu = odczyt.data("data_wpisu", w["data_wpisu"])
    data_uzyskania = odczyt.data("data_uzyskania", w["data_uzyskania"])
    kwota = _kwota(w["kwota"], korekta)
    punkt = _punkt(w["punkt"])
    stawka = _stawka(w["stawka_procent"])
    zdjeto = odczyt.calkowita_lub_brak("zdjeto_z_id", w["zdjeto_z_id"])
    if zdjeto is not None and not korekta:
        raise ZlaWartosc("zdjeto_z_id", zdjeto, "pusto przy wpisie, który nic nie zdejmuje")
    najem = _flaga("najem_prywatny", w["najem_prywatny"])
    przydzial = _zrodlo(c, zrodla, punkt, najem)
    if przydzial is None:
        return None
    zrodlo, przyjeta = przydzial
    return _Pozycja(
        wspolne={
            "data_wpisu": data_wpisu.isoformat(),
            "data_uzyskania": data_uzyskania.isoformat(),
            "numer_dowodu": _numer(w["numer_dowodu"]),
            "zrodlo": zrodlo,
            "punkt": punkt,
            "kwota_gr": kwota,
            "stawka_przeniesiona": stawka,
            "podmiot_powiazany": _flaga("podmiot_powiazany", w["podmiot_powiazany"]),
            "nr_ksef": odczyt.tekst(w["nr_ksef"]),
            "kontrahent_kraj": odczyt.tekst(w["kontrahent_kraj"]),
            "kontrahent_numer": odczyt.tekst(w["kontrahent_id"]),
            "bez_kontrahenta": _flaga("bez_kontrahenta", w["bez_kontrahenta"]),
        },
        kwota_gr=kwota,
        data_uzyskania=data_uzyskania,
        zdjeto=zdjeto,
        przyjeta=przyjeta,
    )


def _korekta(
    p: _Pozycja,
    wpis: _Pozycja,
    korygowany: int,
    pierwsza: bool,
) -> dict[str, SqlWartosc]:
    """Kolumny korekty. Storno znosi wpis do zera, każda inna korekta jest poprawką ze zmniejszeniem."""
    cala = p.kwota_gr == -wpis.kwota_gr and p.data_uzyskania == wpis.data_uzyskania
    zdjeto = p.zdjeto
    if pierwsza and cala and zdjeto is None:
        return {
            **p.wspolne,
            "rodzaj_wpisu": RODZAJ_PRZYCHODU,
            "rodzaj_zapisu": "storno",
            "koryguje_id": korygowany,
            "powod_korekty": POWOD_KOREKTY,
        }
    if zdjeto is None:
        return {
            **p.wspolne,
            "rodzaj_wpisu": "zmniejszenie",
            "dotyczy_id": korygowany,
            "uwagi": ZNACZNIK_BRAK_ZDJECIA,
            "rodzaj_zapisu": "poprawka",
            "koryguje_id": korygowany,
            "powod_korekty": POWOD_KOREKTY,
        }
    return {
        **p.wspolne,
        "rodzaj_wpisu": "zmniejszenie",
        "dotyczy_id": zdjeto,
        "rodzaj_zapisu": "poprawka",
        "koryguje_id": korygowany,
        "powod_korekty": POWOD_KOREKTY,
    }


def _zrodlo(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    punkt: str,
    najem: int | None,
) -> tuple[str, str | None] | None:
    """Źródło pozycji i sprawa, której wybór przyjmuje się jako różnicę w `najem_prywatny`.

    `None`, gdy sprawa czeka na wybór. Zero poza punktem 4 odtworzenie zwróciłoby jako pusto, więc taki
    wpis to odmowa, a nie domysł."""
    if najem == 1:
        return "najem_prywatny", None
    if najem == 0:
        if punkt != PUNKT_NAJEMU:
            raise ZlaWartosc("najem_prywatny", najem, "w tym punkcie pusto albo 1")
        return "dzialalnosc", None
    if punkt != PUNKT_NAJEMU:
        return "dzialalnosc", None
    wybor = c.sprawa(KOD_NAJEMU, zrodla, OPIS_NAJEMU, WYBORY_NAJEMU)
    if wybor is None:
        return None
    return wybor, id_sprawy(KOD_NAJEMU, zrodla)


def _zapisz(
    c: Cel,
    zrodla: tuple[Pochodzenie, ...],
    nr: int,
    wiersz: Mapping[str, SqlWartosc],
    przyjeta: str | None,
) -> None:
    c.wstaw(TABELA, wiersz, zrodla=zrodla, id=nr)
    if przyjeta is not None:
        c.przyjmij_roznice(zrodla[0], "najem_prywatny", przyjeta)


def _kwota(wartosc: object, korekta: bool) -> int:
    """Kwota w groszach ze znakiem. Wpis jest dodatni, korekta ujemna, tak jak w starej tabeli."""
    grosze = odczyt.kwota_gr_lub_brak("kwota", wartosc)
    if grosze is None or grosze == 0:
        raise ZlaWartosc("kwota", wartosc, "kwota różna od zera")
    if korekta and grosze > 0:
        raise ZlaWartosc("kwota", wartosc, "kwota ujemna w korekcie")
    if not korekta and grosze < 0:
        raise ZlaWartosc("kwota", wartosc, "kwota dodatnia we wpisie")
    return grosze


def _stawka(wartosc: object) -> str:
    """Stawka procentowa z starej bazy jako ułamek, np. 8.5 staje się 0.085. Przesunięcie przecinka jest dokładne."""
    napis = odczyt.tekst(wartosc)
    try:
        stawka = Decimal(napis or "")
    except InvalidOperation:
        raise ZlaWartosc("stawka_procent", wartosc, "liczba dziesiętna w procentach") from None
    if not stawka.is_finite() or stawka < 0:
        raise ZlaWartosc("stawka_procent", wartosc, "liczba dziesiętna w procentach")
    return str(stawka.scaleb(-2))


def _punkt(wartosc: object) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None or napis not in PUNKTY:
        raise ZlaWartosc("punkt", wartosc, "punkt 1, 1b, 2, 2a, 2b, 3, 4, 5, 6, 7 albo zbycie_praw")
    return napis


def _numer(wartosc: object) -> str:
    napis = odczyt.tekst(wartosc)
    if napis is None or not 1 <= len(napis.strip()) <= 256:
        raise ZlaWartosc("numer_dowodu", wartosc, "numer dowodu od 1 do 256 znaków")
    return napis


def _flaga(pole: str, wartosc: object) -> int | None:
    """Pole 0 albo 1, albo pusto. Inna liczba nie mieści się w CHECK nowej tabeli."""
    flaga = odczyt.calkowita_lub_brak(pole, wartosc)
    if flaga not in (None, 0, 1):
        raise ZlaWartosc(pole, wartosc, "0, 1 albo pusto")
    return flaga


def _entity_id_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze(TABELA_PODMIOTU)), None)
    return None if wiersz is None else odczyt.tekst(wiersz["entity_id"])


def _nr(wartosc: object) -> int:
    if isinstance(wartosc, bool) or not isinstance(wartosc, int):
        raise ValueError(f"Numer {wartosc!r} powinien być liczbą całkowitą.")
    return wartosc


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.ZAPISY, funkcja=ewidencja),)
