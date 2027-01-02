"""Przeniesienie informacji PIT-11, PIT-11A i PIT-40A z modułu pit.

Stara tabela `informacja_pit` nie ma osoby, więc w spółce cywilnej wiersz nie wie, czyj jest.
Przeniesienie pyta o osobę sprawą `pit_wskaz_wspolnika` i nie przypisuje wiersza samo.
Nowa tabela nie ma kolumny `dochod`, więc gdy stary dochód różni się od przychodu minus kosztów,
decyduje sprawa `pit_informacja_dochod`, a przyjętą różnicę zapisuje się w `przyjete`.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie, id_sprawy
from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo

TABELA = "informacja_pit"
# Migracja 0046 wpisywała czas z `datetime('now')`, czyli UTC bez strefy, więc strefę dopisuje się przy przenoszeniu.
MIGRACJA_UTWORZONO = "0046"
SPRAWA_WSPOLNIKA = "pit_wskaz_wspolnika"
SPRAWA_DOCHOD = "pit_informacja_dochod"
WYBOR_WYLICZONY = "przyjmij_wyliczony"
_FORMA_SPOLKI_CYWILNEJ = "sp_cywilna"
# Długość NIP ma CHECK w nowej tabeli. Sprawdzenie cyfry kontrolnej zostawia się liście, bo stare NIP-y przechodzą bez zmian.
_DLUGOSC_NIP = 10
_KOD_ODRZUCENIA = "przeniesienie.zapis_odrzucony"


def informacje(z: Zrodlo, c: Cel) -> None:
    spolka_cywilna = _forma_prawna(z) == _FORMA_SPOLKI_CYWILNEJ
    osoby = _osoby_do_wyboru(z, c) if spolka_cywilna else ()
    for w in sorted(z.wiersze(TABELA), key=_nr):
        with wiersz_starej(c, TABELA, w["id"]):
            _przenies_wiersz(c, w, spolka_cywilna, osoby)


def _przenies_wiersz(
    c: Cel,
    w: Mapping[str, int | float | str | bytes | None],
    spolka_cywilna: bool,
    osoby: tuple[str, ...],
) -> None:
    nr = odczyt.calkowita("id", w["id"])
    zrodla = (Pochodzenie(TABELA, str(nr)),)
    rok = odczyt.calkowita("rok", w["rok"])
    przychod = _kwota("przychod", w)
    koszty = _kwota("koszty_uzyskania", w)
    dochod = _kwota("dochod", w)
    zaliczka = _kwota("zaliczka", w)
    skladki = _kwota("skladki_spoleczne", w)
    rodzaj = _tekst("rodzaj_informacji", w)
    zrodlo = _tekst("zrodlo", w)
    platnik_nazwa = _tekst("platnik_nazwa", w)
    platnik_nip = _tekst("platnik_nip", w)
    utworzono_stare = _tekst("utworzono", w)
    if not platnik_nazwa.strip() or len(platnik_nip) != _DLUGOSC_NIP:
        c.odmowa(
            _KOD_ODRZUCENIA,
            zrodla,
            "Informacja ma pustą nazwę płatnika albo NIP o innej długości niż dziesięć znaków.",
            "Popraw informację w starym programie.",
        )
        return
    utworzono = na_utc(utworzono_stare, MIGRACJA_UTWORZONO)

    dochod_roznica = dochod != przychod - koszty
    # Oba pytania zadaje się od razu, żeby raport pokazał wszystkie sprawy tej informacji naraz.
    osoba_wybor: str | None = None
    if spolka_cywilna:
        osoba_wybor = c.sprawa(
            SPRAWA_WSPOLNIKA,
            zrodla,
            "Której osoby dotyczy ta informacja? Stary program nie zapisywał osoby przy informacji.",
            osoby,
        )
    dochod_wybor: str | None = None
    if dochod_roznica:
        dochod_wybor = c.sprawa(
            SPRAWA_DOCHOD,
            zrodla,
            "Dochód z dawnego programu różni się od przychodu minus kosztów. Przyjąć wyliczony?",
            (WYBOR_WYLICZONY,),
        )
    if (spolka_cywilna and osoba_wybor is None) or (dochod_roznica and dochod_wybor is None):
        # Bez odpowiedzi wiersz zostaje w sprawach, a nie trafia do bazy z domyślną osobą albo kwotą.
        return
    if dochod_roznica:
        c.przyjmij_roznice(zrodla[0], "dochod", id_sprawy(SPRAWA_DOCHOD, zrodla))
    osoba_id = None if osoba_wybor is None else int(osoba_wybor)
    c.wstaw(
        TABELA,
        {
            "rok": rok,
            "osoba_id": osoba_id,
            "rodzaj": rodzaj,
            "platnik_nazwa": platnik_nazwa,
            "platnik_nip": platnik_nip,
            "zrodlo": zrodlo,
            "przychod_gr": przychod,
            "koszty_gr": koszty,
            "zaliczka_gr": zaliczka,
            "skladki_spoleczne_gr": skladki,
            # Stary program nie pytał o przychód zwolniony, więc brak odpowiedzi to puste pole.
            "zwolnione_gr": None,
            "uwagi": odczyt.tekst(w["uwagi"]),
            "utworzono": utworzono,
        },
        zrodla=zrodla,
        id=nr,
    )


def _osoby_do_wyboru(z: Zrodlo, c: Cel) -> tuple[str, ...]:
    # Osoby z kartoteki już są w `c` z fazy KARTOTEKI. Ich numery w nowej bazie są odpowiedziami sprawy.
    wynik: list[str] = []
    for w in z.wiersze("ubezpieczony"):
        nowe = c.nowe_id(Pochodzenie("ubezpieczony", str(w["id"])), "osoba")
        if nowe is not None:
            wynik.append(str(nowe))
    return tuple(wynik)


def _forma_prawna(z: Zrodlo) -> str | None:
    firma = z.konfiguracja.get("firma")
    if not isinstance(firma, Mapping):
        return None
    forma = firma.get("forma_prawna")
    return forma if isinstance(forma, str) else None


def _kwota(pole: str, w: Mapping[str, int | float | str | bytes | None]) -> int:
    grosze = odczyt.kwota_gr_lub_brak(pole, w[pole])
    if grosze is None:
        raise odczyt.ZlaWartosc(pole, None, "kwota z dwoma miejscami po kropce")
    return grosze


def _tekst(pole: str, w: Mapping[str, int | float | str | bytes | None]) -> str:
    tekst = odczyt.tekst(w[pole])
    if tekst is None:
        raise odczyt.ZlaWartosc(pole, None, "tekst")
    return tekst


def _nr(w: Mapping[str, int | float | str | bytes | None]) -> int:
    # Klucz sortowania tylko porządkuje wiersze. Zły typ numeru zgłasza wiersz w `wiersz_starej`, więc tu go nie sprawdza.
    numer = w["id"]
    return numer if isinstance(numer, int) else 0


TABELA_IKZE = "zeznanie_pit36_ikze_wplata"
TABELA_INTERNET = "zeznanie_pit36_internet"
TABELA_DAROWIZN = "zeznanie_pit36_darowizna"
TABELA_ODLICZEN = "zeznanie_odliczenie"
# Stare nazwy rodzajów darowizny zamienia się na nazwy nowej tabeli, bo kontrola sumuje je po nowych nazwach.
_RODZAJE_DAROWIZN: Mapping[str, str] = {
    "pozytku": "pozytek",
    "kultu": "kult",
    "krwiodawstwa": "krew",
    "ksztalcenia": "ksztalcenie",
    "odbudowy": "odbudowa",
    "odrebna": "odrebna",
}
# Stara darowizna krwi trzyma kwotę, więc litry liczy się z kwoty po 130 zł za litr, zaokrąglone do 6 miejsc.
_REKOMPENSATA_KRWI = Decimal(130)
_MIEJSCA_LITROW = Decimal("0.000001")


def odliczenia(z: Zrodlo, c: Cel) -> None:
    for w in sorted(z.wiersze(TABELA_IKZE), key=_nr):
        with wiersz_starej(c, TABELA_IKZE, w["id"]):
            _przenies_ikze(c, w)
    for w in sorted(z.wiersze(TABELA_INTERNET), key=_rok):
        with wiersz_starej(c, TABELA_INTERNET, w["rok"]):
            _przenies_internet(c, w)
    for w in sorted(z.wiersze(TABELA_DAROWIZN), key=_nr):
        with wiersz_starej(c, TABELA_DAROWIZN, w["id"]):
            _przenies_darowizne(c, w)


def _przenies_ikze(c: Cel, w: Mapping[str, int | float | str | bytes | None]) -> None:
    nr = odczyt.calkowita("id", w["id"])
    c.wstaw(
        TABELA_ODLICZEN,
        {
            "rok": odczyt.calkowita("rok", w["rok"]),
            "osoba_id": None,
            "rodzaj": "ikze",
            "data": odczyt.data("data_wplaty", w["data_wplaty"]).isoformat(),
            "kwota_gr": odczyt.calkowita("kwota_grosze", w["kwota_grosze"]),
            "utworzono": _tekst("wpisano_ts", w),
        },
        zrodla=(Pochodzenie(TABELA_IKZE, str(nr)),),
    )


def _przenies_internet(c: Cel, w: Mapping[str, int | float | str | bytes | None]) -> None:
    rok = odczyt.calkowita("rok", w["rok"])
    c.wstaw(
        TABELA_ODLICZEN,
        {
            "rok": rok,
            "osoba_id": None,
            "rodzaj": "internet",
            "kwota_gr": odczyt.calkowita("wydatki_grosze", w["wydatki_grosze"]),
            "rok_pierwszego": odczyt.calkowita("rok_pierwszego_odliczenia", w["rok_pierwszego_odliczenia"]),
            "utworzono": _tekst("wpisano_ts", w),
        },
        zrodla=(Pochodzenie(TABELA_INTERNET, str(rok)),),
    )


def _przenies_darowizne(c: Cel, w: Mapping[str, int | float | str | bytes | None]) -> None:
    nr = odczyt.calkowita("id", w["id"])
    stary_rodzaj = _tekst("rodzaj", w)
    rodzaj = _RODZAJE_DAROWIZN.get(stary_rodzaj)
    if rodzaj is None:
        raise odczyt.ZlaWartosc("rodzaj", stary_rodzaj, "rodzaj darowizny ze starego programu")
    kwota = odczyt.calkowita("kwota_grosze", w["kwota_grosze"])
    c.wstaw(
        TABELA_ODLICZEN,
        {
            "rok": odczyt.calkowita("rok", w["rok"]),
            "osoba_id": None,
            "rodzaj": "darowizna",
            "kwota_gr": kwota,
            "litry": _litry(kwota) if rodzaj == "krew" else None,
            "rodzaj_darowizny": rodzaj,
            "obdarowany": _tekst("nazwa_obdarowanego", w),
            "identyfikator_obdarowanego": _tekst("identyfikator", w),
            # Pusty kraj to brak kraju, tak jak przy krwi, którą przenosi się bez kraju.
            "kraj": _kraj_lub_brak(w),
            "utworzono": _tekst("wpisano_ts", w),
        },
        zrodla=(Pochodzenie(TABELA_DAROWIZN, str(nr)),),
    )


def _litry(kwota_gr: int) -> str:
    litry = (Decimal(kwota_gr) / Decimal(100) / _REKOMPENSATA_KRWI).quantize(_MIEJSCA_LITROW, rounding=ROUND_HALF_UP)
    return format(litry.normalize(), "f")


def _kraj_lub_brak(w: Mapping[str, int | float | str | bytes | None]) -> str | None:
    kraj = odczyt.tekst(w["kraj"])
    return None if kraj is None or not kraj.strip() else kraj


def _rok(w: Mapping[str, int | float | str | bytes | None]) -> int:
    # Klucz sortowania tylko porządkuje wiersze, a zły typ zgłasza wiersz w `wiersz_starej`.
    numer = w["rok"]
    return numer if isinstance(numer, int) else 0


LADOWANIE: tuple[Ladowanie, ...] = (
    Ladowanie(faza=Faza.DECYZJE_I_OBLICZENIA, funkcja=informacje),
    Ladowanie(faza=Faza.DECYZJE_I_OBLICZENIA, funkcja=odliczenia),
)
