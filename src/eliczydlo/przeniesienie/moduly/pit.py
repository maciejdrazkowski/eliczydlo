"""Przeniesienie informacji PIT-11, PIT-11A i PIT-40A z modułu pit.

Stara tabela `informacja_pit` nie ma osoby, więc w spółce cywilnej wiersz nie wie, czyj jest.
Przeniesienie pyta o osobę sprawą `pit_wskaz_wspolnika` i nie przypisuje wiersza samo.
Nowa tabela nie ma kolumny `dochod`, więc gdy stary dochód różni się od przychodu minus kosztów,
informacja się odmawia. Kwoty nie przyjmuje się jako różnicy, a poprawę robi się w starym programie.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo

TABELA = "informacja_pit"
# Migracja 0046 wpisywała czas z `datetime('now')`, czyli UTC bez strefy, więc strefę dopisuje się przy przenoszeniu.
MIGRACJA_UTWORZONO = "0046"
SPRAWA_WSPOLNIKA = "pit_wskaz_wspolnika"
_FORMA_SPOLKI_CYWILNEJ = "sp_cywilna"
_ROLA_WLASCICIELA = "wlasciciel"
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
    osoby: tuple[tuple[str, str], ...],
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

    osoba_wybor: str | None = None
    if spolka_cywilna:
        if not osoby:
            c.odmowa(
                _KOD_ODRZUCENIA,
                zrodla,
                f"Spółka cywilna nie ma żadnej osoby, której można przypisać informację płatnika {platnik_nazwa}, "
                f"NIP {platnik_nip}, rok {rok}. Lista osób z rolą właściciela jest pusta.",
                "Sprawdź w raporcie, czy właściciel spółki jest przeniesiony. Uzupełnij go w starym programie "
                "w kartotece osób i ponów przeniesienie. Stary plik zostaje bez zmian.",
            )
            return
        osoba_wybor = c.sprawa(
            SPRAWA_WSPOLNIKA,
            zrodla,
            _opis_wspolnika(platnik_nazwa, rok, przychod, osoby),
            tuple(nr for nr, _ in osoby),
        )
    if dochod != przychod - koszty:
        c.odmowa(
            _KOD_ODRZUCENIA,
            zrodla,
            f"Informacja płatnika {platnik_nazwa}, NIP {platnik_nip}, rok {rok}: dochód {_zl(dochod)} zł, "
            f"a przychód {_zl(przychod)} zł minus koszty {_zl(koszty)} zł daje {_zl(przychod - koszty)} zł.",
            "Popraw dochód w tej informacji w starym programie, tak by był równy przychodowi minus kosztom, "
            "i ponów przeniesienie. Stary plik zostaje bez zmian.",
        )
        return
    if spolka_cywilna and osoba_wybor is None:
        # Bez odpowiedzi wiersz zostaje w sprawach, a nie trafia do bazy z domyślną osobą.
        return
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


def _osoby_do_wyboru(z: Zrodlo, c: Cel) -> tuple[tuple[str, str], ...]:
    # Osoby z kartoteki już są w `c` z fazy KARTOTEKI. Ich numery w nowej bazie są odpowiedziami sprawy.
    # Wspólnikiem spółki cywilnej jest tylko właściciel, więc pracownik i osoba współpracująca odpadają.
    wynik: list[tuple[str, str]] = []
    for w in z.wiersze("ubezpieczony"):
        if odczyt.tekst(w["rola"]) != _ROLA_WLASCICIELA:
            continue
        nowe = c.nowe_id(Pochodzenie("ubezpieczony", str(w["id"])), "osoba")
        if nowe is not None:
            wynik.append((str(nowe), _nazwa_osoby(w)))
    return tuple(wynik)


def _opis_wspolnika(platnik: str, rok: int, przychod: int, osoby: tuple[tuple[str, str], ...]) -> str:
    legenda = ", ".join(f"{nr} = {nazwa}" for nr, nazwa in osoby)
    return (
        f"Której osoby dotyczy informacja PIT-11 płatnika {platnik} za {rok} r. z przychodem {_zl(przychod)} zł? "
        f"Stary program nie zapisywał osoby przy informacji. Legenda, numer = imię i nazwisko: {legenda}."
    )


def _nazwa_osoby(w: Mapping[str, int | float | str | bytes | None]) -> str:
    imie = odczyt.tekst(w["imie"]) or ""
    nazwisko = odczyt.tekst(w["nazwisko"]) or ""
    return f"{imie} {nazwisko}".strip()


def _zl(grosze: int) -> str:
    return f"{Decimal(grosze) / 100:.2f}"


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


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.DECYZJE_I_OBLICZENIA, funkcja=informacje),)
