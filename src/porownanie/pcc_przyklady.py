"""Przykłady PCC z FE przez oba adaptery: każda strona w osobnym procesie, potem porównanie z liczbami.

Z katalogu `src/`:
    python3 -B -m porownanie.pcc_przyklady stary --katalog K
    python3 -B -m porownanie.pcc_przyklady nowy --katalog K
    python3 -B -m porownanie.pcc_przyklady porownaj --katalog K

Każdy przykład w zakresie to jedno zdarzenie (zapis) i jedno pytanie o podatek i termin. Strona stara ładuje tylko
`stary`, nowa tylko `nowy`; ten moduł nie importuje żadnego z adapterów, żeby każdy proces ładował tylko swoją stronę.
`porownaj` wypisuje liczby przypadków (zgodne, rozstrzygnięte, nierozstrzygnięte), zapisuje `roznice.json` i kończy kodem:
0 gdy nie ma nierozstrzygniętych przypadków, 1 gdy są, 2 przy błędzie przygotowania.
"""

import argparse
import dataclasses
import sys
import tomllib
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from porownanie import rozstrzygniecia
from porownanie.adaptery.bledy import POLA_STAREGO_PROGRAMU, BrakFunkcji
from porownanie.model import Chwila, Obserwacja, Odpowiedz, Pytanie, Rodzaj, Roznica, Srodowisko, Zdarzenie
from porownanie.porownaj import porownaj
from porownanie.strony import BladPrzygotowania, adapter
from porownanie.zapis import wczytaj, zapisz
from przyklady.format import BladPrzykladu, Przyklad, wczytaj_modul

MODUL = "pcc"
OPERACJA_ZAPISU = "pcc.czynnosc_zapisz"
PYTANIE = "pcc.czynnosc"
POLA = ("podatek", "pcc.termin_zaplaty")
# Termin po powołaniu ma własny klucz (ujawniona pożyczka po końcu pięciu lat). Dołącza się tylko do przykładu, który go podaje.
POLE_PO_POWOLANIU = "pcc.termin_po_powolaniu"
KATALOG_FIREM = Path(__file__).resolve().parent / "firmy"
# Fikcyjna firma dla każdej formy: daje nazwę, NIP i początek działalności do configu i bazy.
FIRMY: dict[str, str] = {"JDG": "F01", "SPOLKA_CYWILNA": "F05", "SPOLKA_ZOO": "F07"}
# Forma z cech przykładu na `forma_prawna` starego configu.
FORMY_STARE: dict[str, str] = {"JDG": "jdg", "SPOLKA_CYWILNA": "sp_cywilna", "SPOLKA_ZOO": "sp_zoo"}
# Rodzaje czynności z zapisem, które przebieg porównuje. Stary program dla rodzaju spoza swojego zestawu zgłasza BRAK_FUNKCJI.
RODZAJE_ZAKRESU = frozenset(
    {
        "ZAKUP_OD_OSOBY_PRYWATNEJ",
        "POZYCZKA_ZACIAGNIETA",
        "POZYCZKA_UDZIELONA",
        "UMOWA_SPOLKI",
        "ZMIANA_UMOWY_SPOLKI",
        "POZYCZKA_UJAWNIONA",
    }
)
PLIK_ODPOWIEDZI_STAREGO = "stary.json"
PLIK_ODPOWIEDZI_NOWEGO = "nowy.json"
PLIK_ROZNIC = "roznice.json"
PLIK_CONFIG = "config.toml"
PLIK_STARA = "stara.sqlite"
PLIK_NOWA = "nowa.sqlite"
# Profile PIT ma osoba fizyczna, a CIT spółka z o.o. Spółka cywilna nie ma profilu: opodatkowanie bierze od wspólników.
_PROFILE_PIT = frozenset({"SKALA", "LINIOWY", "RYCZALT"})
# Zegar do zakładania bazy nowego silnika. Dzień porównania podaje kontekst `porownanie.nowe` z dnia przykładu.
_TERAZ = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


@dataclasses.dataclass(frozen=True, slots=True)
class Sprawa:
    przyklad: Przyklad
    dane: tuple[tuple[str, str], ...]
    firma: dict[str, object]


def _firma(id: str) -> dict[str, object]:
    return tomllib.loads((KATALOG_FIREM / id / "firma.toml").read_text(encoding="utf-8"))


def zakres(przyklady: tuple[Przyklad, ...]) -> tuple[tuple[Sprawa, ...], tuple[str, ...]]:
    """Przykłady w zakresie i powody wykluczenia pozostałych. Przykład bez rodzaju albo poza obsługiwanymi rodzajami jest poza zakresem."""
    w_zakresie: list[Sprawa] = []
    poza: list[str] = []
    for p in przyklady:
        rodzaj = p.dane.get("rodzaj")
        if rodzaj is None:
            poza.append(f"{p.id}: bez rodzaju zapisu (zakup od firmy albo zbiorcza), poza przebiegiem")
            continue
        if rodzaj not in RODZAJE_ZAKRESU:
            raise BladPrzygotowania(f"{p.id}: rodzaj {rodzaj} bez decyzji, czy jest w przebiegu")
        forma = p.cechy["forma"]
        if forma not in FIRMY:
            raise BladPrzygotowania(f"{p.id}: forma {forma} bez fikcyjnej firmy")
        w_zakresie.append(Sprawa(p, _pary(p.dane), _firma(FIRMY[forma])))
    return tuple(w_zakresie), tuple(poza)


def _pary(dane: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    return tuple((k, _tekst(v)) for k, v in sorted(dane.items()))


def _tekst(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str):
        return v
    # Liczby dziesiętne i liczby całkowite zapisują się tak, jak je podał przykład.
    return str(v)


def _pominiete(sprawa: Sprawa) -> tuple[str, ...]:
    return tuple(sorted(k for k, _ in sprawa.dane if k not in POLA_STAREGO_PROGRAMU))


def _katalog_sprawy(katalog: Path, sprawa: Sprawa) -> Path:
    d = katalog / sprawa.przyklad.id.replace("/", "_")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _config(d: Path, sprawa: Sprawa) -> None:
    firma = sprawa.firma
    od = firma["okres"][0]["od"]  # type: ignore[index]
    forma = sprawa.przyklad.cechy["forma"]
    (d / PLIK_CONFIG).write_text(
        f'[firma]\nnazwa = "{firma["nazwa"]}"\nnip = "{firma["nip"]}"\nforma_prawna = "{FORMY_STARE[forma]}"\n\n'
        f'[sciezki]\nbaza_danych = "{PLIK_STARA}"\n\n[dzialalnosc]\ndata_rozpoczecia = {od.isoformat()}\n',
        encoding="utf-8",
    )


def _pola(sprawa: Sprawa) -> tuple[str, ...]:
    """Pola porównywane dla przykładu: zawsze podatek i termin zapłaty, a termin po powołaniu tylko gdy przykład go podaje."""
    if any(klucz == POLE_PO_POWOLANIU for klucz, _ in sprawa.przyklad.oczekiwane.ustalenia):
        return (*POLA, POLE_PO_POWOLANIU)
    return POLA


def _przebieg(ad: object, s: Srodowisko, sprawa: Sprawa) -> Odpowiedz:
    """Jedno zdarzenie i jedno pytanie. Odmowa programu to obserwacja `*`, a brak funkcji to `BRAK_FUNKCJI` na obu polach."""
    pola = _pola(sprawa)
    zdarzenie = Zdarzenie(
        nr=1, modul=MODUL, dzien=sprawa.przyklad.na_dzien, operacja=OPERACJA_ZAPISU, dane=sprawa.dane
    )
    pytanie = Pytanie(
        nr=1,
        modul=MODUL,
        na_dzien=sprawa.przyklad.na_dzien,
        chwila=Chwila.NA_KONCU,
        co=PYTANIE,
        dane=sprawa.dane,
        pola=pola,
        zalezy_od=(),
    )
    przypadek = f"przyklad:{sprawa.przyklad.id}"
    try:
        ad.wykonaj(s, zdarzenie)  # type: ignore[attr-defined]
        obserwacje = ad.odpowiedz(s, pytanie)  # type: ignore[attr-defined]
    except BrakFunkcji:
        obserwacje = tuple(Obserwacja(pole, Rodzaj.BRAK_FUNKCJI, "") for pole in pola)
    except Exception as blad:
        # Odmowa programu niesie kod (`Odmowa` nowego silnika, `KsiegiError` i `NieprawidloweDaneError` starego).
        # Błąd programu nie ma kodu i przerywa przebieg.
        kod = getattr(blad, "kod", None)
        if not isinstance(kod, str):
            raise
        # Pola zostają te same co po drugiej stronie, bo porownaj zestawia pola jednej strony z obserwacjami drugiej.
        return Odpowiedz(przypadek, pola, (Obserwacja("*", Rodzaj.ODMOWA, kod),))
    return Odpowiedz(przypadek, pola, obserwacje)


def _stary(katalog: Path, sprawy: tuple[Sprawa, ...]) -> int:
    from eliczydlo.core.db import migruj, polacz
    from eliczydlo.core.podmiot import zapisz_podmiot

    ad = adapter(MODUL, "stary")
    wyniki: list[Odpowiedz] = []
    for sprawa in sprawy:
        d = _katalog_sprawy(katalog, sprawa)
        _config(d, sprawa)
        (d / PLIK_STARA).unlink(missing_ok=True)
        conn = polacz(d / PLIK_STARA)
        try:
            migruj(conn)
            zapisz_podmiot(conn, str(sprawa.firma["nip"]), str(sprawa.firma["nazwa"]))
        finally:
            conn.close()
        s = Srodowisko(katalog=d, baza=d / PLIK_STARA, config=d / PLIK_CONFIG, dzien=sprawa.przyklad.na_dzien)
        wyniki.append(_przebieg(ad, s, sprawa))
    zapisz(katalog / PLIK_ODPOWIEDZI_STAREGO, tuple(wyniki))
    return len(wyniki)


def _nowy(katalog: Path, sprawy: tuple[Sprawa, ...]) -> int:
    from eliczydlo.silnik import baza

    ad = adapter(MODUL, "nowy")
    wyniki: list[Odpowiedz] = []
    for sprawa in sprawy:
        d = _katalog_sprawy(katalog, sprawa)
        _config(d, sprawa)
        (d / PLIK_NOWA).unlink(missing_ok=True)
        firma = sprawa.firma
        cechy = sprawa.przyklad.cechy
        forma, ksiega, opodatkowanie, vat = (cechy[k] for k in ("forma", "ksiega", "opodatkowanie", "vat"))
        od = firma["okres"][0]["od"].isoformat()  # type: ignore[index]
        utworzono = f"{od}T00:00:00.000Z"
        conn = baza.otworz(d / PLIK_NOWA)
        try:
            baza.migruj(conn, teraz=_TERAZ)
            conn.execute(
                "INSERT INTO podmiot (id, nip, data_rozpoczecia, utworzono) VALUES (1, ?, ?, ?)",
                (str(firma["nip"]), od, utworzono),
            )
            conn.execute(
                "INSERT INTO ustawienie (klucz, wartosc, od, utworzono) VALUES ('firma.nazwa', ?, ?, ?)",
                (str(firma["nazwa"]), od, utworzono),
            )
            conn.execute(
                "INSERT INTO forma_prawna (forma, ksiega, od, utworzono) VALUES (?, ?, ?, ?)",
                (forma, ksiega, od, utworzono),
            )
            conn.execute("INSERT INTO profil_vat (status, od, utworzono) VALUES (?, ?, ?)", (vat.lower(), od, utworzono))
            if opodatkowanie in _PROFILE_PIT:
                conn.execute(
                    "INSERT INTO profil_pit (forma, od, utworzono) VALUES (?, ?, ?)", (opodatkowanie, od, utworzono)
                )
            elif opodatkowanie == "CIT":
                conn.execute(
                    "INSERT INTO profil_cit (status, zaliczki, podstawa, od, utworzono) VALUES ('pozostaly', 'miesieczna', ?, ?, ?)",
                    (f"przyklad PCC, firma fikcyjna {firma['nip']}", od, utworzono),
                )
            elif opodatkowanie != "U_WSPOLNIKOW":
                # Spółka cywilna nie ma profilu, bo opodatkowanie bierze od wspólników. Inna wartość to błąd przygotowania.
                raise BladPrzygotowania(f"{sprawa.przyklad.id}: brak profilu dla opodatkowania {opodatkowanie}")
        finally:
            conn.close()
        s = Srodowisko(katalog=d, baza=d / PLIK_NOWA, config=d / PLIK_CONFIG, dzien=sprawa.przyklad.na_dzien)
        wyniki.append(_przebieg(ad, s, sprawa))
    zapisz(katalog / PLIK_ODPOWIEDZI_NOWEGO, tuple(wyniki))
    return len(wyniki)


def _porownaj(katalog: Path, poza: tuple[str, ...] = (), pominiete: tuple[str, ...] = ()) -> int:
    stary = {o.przypadek: o for o in wczytaj(katalog / PLIK_ODPOWIEDZI_STAREGO, Odpowiedz)}
    nowy = {o.przypadek: o for o in wczytaj(katalog / PLIK_ODPOWIEDZI_NOWEGO, Odpowiedz)}
    if set(stary) != set(nowy):
        raise BladPrzygotowania("odpowiedzi stron mają różne przypadki")
    wpisy = rozstrzygniecia.wczytaj(MODUL)
    przyklady = wczytaj_modul(MODUL)
    wszystkie: list[Roznica] = []
    na_przypadek: dict[str, tuple[Roznica, ...]] = {}
    for przypadek in sorted(stary):
        roznice = tuple(
            dataclasses.replace(r, przypadek=przypadek)
            for r in porownaj(stary[przypadek].pola, stary[przypadek].obserwacje, nowy[przypadek].obserwacje)
        )
        na_przypadek[przypadek] = roznice
        wszystkie.extend(roznice)
    zapisz(katalog / PLIK_ROZNIC, tuple(wszystkie))
    braki = rozstrzygniecia.zastosuj(tuple(wszystkie), wpisy, przyklady, frozenset(stary))

    zgodne = rozstrzygniete = nierozstrzygniete = 0
    for przypadek, roznice in na_przypadek.items():
        bledy_przypadku = [b for b in braki if b.startswith(przypadek.removeprefix("przyklad:") + ":")]
        nierozstrzygnete = [r for r in roznice if not _rozstrzygnieta(r, wpisy)]
        if not roznice and not bledy_przypadku:
            zgodne += 1
        elif not nierozstrzygnete and not bledy_przypadku:
            rozstrzygniete += 1
        else:
            nierozstrzygniete += 1
            for r in nierozstrzygnete:
                print(f"NIEROZSTRZYGNIETE {przypadek} {r.pole}: stary={r.stary.rodzaj.name}:{r.stary.wartosc} nowy={r.nowy.rodzaj.name}:{r.nowy.wartosc}")
            for b in bledy_przypadku:
                print(f"BLAD ROZSTRZYGNIECIA {b}")
    for r in wszystkie:
        print(f"ROZNICA {r.przypadek} {r.pole}: stary={r.stary.wartosc or '-'} nowy={r.nowy.wartosc or '-'}")
    for p in pominiete:
        print(f"POMINIETE PRZEZ STARY {p}")
    for p in poza:
        print(f"POZA ZAKRESEM {p}")
    print(f"przypadki zgodne: {zgodne}")
    print(f"przypadki rozstrzygniete: {rozstrzygniete}")
    print(f"przypadki nierozstrzygniete: {nierozstrzygniete}")
    return 0 if nierozstrzygniete == 0 else 1


def _rozstrzygnieta(roznica: Roznica, wpisy: tuple[rozstrzygniecia.Rozstrzygniecie, ...]) -> bool:
    return any(m.przypadek == roznica.przypadek and m.pole == roznica.pole for w in wpisy for m in w.miejsca)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="porownanie.pcc_przyklady")
    parser.add_argument("strona", choices=("stary", "nowy", "porownaj"))
    parser.add_argument("--katalog", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        args.katalog.mkdir(parents=True, exist_ok=True)
        sprawy, poza = zakres(wczytaj_modul(MODUL))
        if args.strona == "stary":
            print(f"stary: {_stary(args.katalog, sprawy)} przypadków")
            return 0
        if args.strona == "nowy":
            print(f"nowy: {_nowy(args.katalog, sprawy)} przypadków")
            return 0
        pominiete = tuple(f"{s.przyklad.id}: pola {', '.join(_pominiete(s))}" for s in sprawy if _pominiete(s))
        return _porownaj(args.katalog, poza, pominiete)
    except (BladPrzygotowania, BladPrzykladu, OSError, ValueError) as blad:
        print(f"BLAD PRZYGOTOWANIA: {blad}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
