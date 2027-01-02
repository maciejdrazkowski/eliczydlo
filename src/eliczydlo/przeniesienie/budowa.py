"""Budowa nowej bazy z gotowych modułów i raport z dowodem.

Nowa baza powstaje obok starej, a stara zostaje tylko czytana. Tabela modułu, który nie jest
gotowy, przechodzi tylko wtedy, gdy jest pusta. Dane takiej tabeli to odmowa, a przy
przeniesieniu częściowym raport mówi, czego zabrakło.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import cast

import eliczydlo
from eliczydlo.przepisy import zbior
from eliczydlo.przeniesienie import gotowosc
from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import OdmowaPrzeniesienia, Pochodzenie, SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.dowod import dowod, skrot_tabeli
from eliczydlo.przeniesienie.ladowanie import WynikLadowania, zaladuj
from eliczydlo.przeniesienie.liczenie import KontrolaLiczenia, ZmianaLiczenia
from eliczydlo.przeniesienie.opis import OpisModulu, TypKolumny, wczytaj_gotowe
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.przeniesienie.zrodlo import Zrodlo, otworz_kopie, schemat
from eliczydlo.silnik import baza
from eliczydlo.silnik.baza.firma import wczytaj_firme
from eliczydlo.silnik.firma import Firma
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import Porty
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.silnik.zegar import Zegar

OPISY_DIR = Path(__file__).with_name("opisy")
# Kolumna `modul` mówi, który moduł jest właścicielem tabeli. Plik należy do silnika bazy,
# a przeniesienie czyta z niego tylko tę kolumnę.
LOS_TABEL = Path(__file__).resolve().parents[1] / "silnik" / "baza" / "los_tabel.tsv"
# Do skrótu wchodzą tylko klucze o losie `firma`. Klucze komputera i wycofane nie zmieniają raportu.
LOS_KONFIGURACJI = Path(__file__).resolve().parent / "los_konfiguracji.tsv"
# Los klucza, którego wartość należy do modułu, który jeszcze nie jest w budowie: `modul:<nazwa>`.
_PREFIKS_MODULU = "modul:"
# Te tabele zmieniają się same, przy kopii albo sprawdzeniu KSeF. Gdyby weszły do skrótu,
# zgoda na raport przestałaby pasować bez żadnej zmiany w księgach.
_BEZ_SKROTU = frozenset({"dziennik_zdarzen", "kopia_zapasowa", "kolejka_zadan", "ksef_stan_pobierania"})


@dataclass(frozen=True, slots=True)
class _Plan:
    """Tabele pominięte i braki ustalone przed jakimkolwiek zapisem."""

    pominiete: tuple[str, ...]
    brakujace: tuple[str, ...]
    ostrzezenia: tuple[str, ...]
    pelny: bool
    # Tabele z danymi, których moduł nie jest gotowy. Odmowa wymienia je obok modułów.
    niegotowe_tabele: tuple[str, ...] = ()
    # Pierwsza odmowa z kolumny albo tabeli bez losu. Odkładana, żeby lista modułów była pierwsza.
    bez_losu: Odmowa | None = None


def zbuduj(
    kopia: Path,
    config: Path,
    nowa: Path,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
    *,
    czesciowo: bool,
) -> Raport:
    """Buduje `nowa` z gotowych `moduly` i składa raport z dowodem.

    Tabela z danymi spoza `moduly` daje `Odmowa` `modul_niegotowy`, gdy `czesciowo` jest `False`.
    Moduły wymagane przez cechy firmy w każdym jej okresie (`gotowosc.brakujace`) idą do `brakujace_moduly`
    i też dają `modul_niegotowy`, gdy `czesciowo` jest `False`. Przy `True` przechodzi dalej, a raport ma `pelny = False`.
    Odmowa z planu wychodzi przed zapisem. Odmowa z cech przychodzi po zapisie, bo firmę czyta się z nowej bazy,
    więc plik nowej bazy jest wtedy usuwany."""
    if nowa.exists():
        raise ValueError(f"Baza {nowa.name} już istnieje, a budowa zaczyna od pustego pliku.")
    opisy = wczytaj_gotowe(OPISY_DIR, moduly)
    z = otworz_kopie(kopia, config)
    try:
        # Bez wiersza podmiot nie wiadomo, czyja jest ta baza, więc każdy wpis wyglądałby na cudzy.
        # Odmowa idzie przed planem i ładowaniem, a stara baza zostaje bez zmian.
        if next(iter(z.wiersze("podmiot")), None) is None:
            raise Odmowa(
                kod="firma.brak",
                komunikat="Stara baza nie ma wiersza podmiot, czyli nie wiadomo, której firmy jest. Nic nie zostało usunięte ani przeniesione.",
                co_dalej=(
                    "Sprawdź, czy wskazano właściwą starą bazę tej firmy. Jeśli tak, najpierw zachowaj kopię obecnego pliku, "
                    "bo odtworzenie z kopii cofnie wpisy dopisane po jej wykonaniu. Potem odtwórz stary plik z kopii "
                    "i ponów przeniesienie."
                ),
            )
        nazwy = tuple(sorted({k.tabela for k in schemat(z.polaczenie).kolumny}))
        plan = _plan(z, nazwy, moduly, opisy, czesciowo=czesciowo)
        niegotowe = _klucze_niegotowych(z.konfiguracja, moduly)
        niepuste = frozenset(t for t in nazwy if next(z.wiersze(t), None) is not None)
        brak = tuple(sorted({*plan.brakujace, *(modul for _, modul in niegotowe)}))
        if plan.bez_losu is not None:
            # Lista niegotowych modułów idzie przed odmową bez losu, więc do niej wchodzą też moduły stałe z P1.
            raise _z_lista_modulow(plan.bez_losu, tuple(sorted({*brak, *_stale_brakujace()})))
        if not czesciowo and brak:
            # Wszystkie niegotowe moduły w jednej odmowie, żeby użytkownik widział pełną listę naraz.
            raise odmowa_niegotowych(brak, plan.niegotowe_tabele)
        skrot = _skrot(z, nazwy, wybory)
        # Wiersze obcego podmiota i nieczytelnego ENTITY_ID liczy się przed ładowaniem, a odmowy scala po nim z odmowami modułów.
        # Cudzy podmiot i nieczytelny ENTITY_ID to błąd danych, więc sprawdza się także tabele `rdzen`, gdy ten moduł nie jest w budowie.
        przeglad = _przeglad_entity(z, wczytaj_gotowe(OPISY_DIR, tuple(sorted({*moduly, "rdzen"}))))
        wynik = _ladowanie(z, nowa, moduly, wybory, zegar)
        wynik = replace(wynik, odmowy=_bez_powtorek(wynik.odmowy, przeglad.obce, przeglad.nieczytelne))
        znikajace = _znikajace_klucze(z.konfiguracja)
    finally:
        z.zamknij()
    # Cechy firmy biorą się z nowej bazy, tak samo jak przy przełączeniu, a nie z samych niepustych tabel.
    # Odmowa albo sprawa zostawia firmę bez podmiotu w nowej bazie, więc odczyt firmy może dać `firma.brak`.
    niepewna = bool(wynik.sprawy or wynik.odmowy)
    # Bez `rdzen` w budowie cechy firmy czyta się z osobnego przebiegu tego modułu. Jego odmowy i sprawy idą do raportu,
    # bo dane zepsute w `rdzen` są błędem starej bazy, nawet gdy moduł nie jest w budowie.
    nieuzyte = wynik.nieuzyte_wybory
    if "rdzen" in moduly:
        cechowe = _brakujace_cech(nowa, niepuste, moduly, niepewna)
        sprawy_cech: tuple[SprawaPrzeniesienia, ...] = ()
        odmowy_cech: tuple[OdmowaPrzeniesienia, ...] = ()
    else:
        cechowe, rdzen = _brakujace_z_rdzenia(kopia, config, nowa, niepuste, wybory, zegar)
        sprawy_cech, odmowy_cech = rdzen.sprawy, rdzen.odmowy
        # Odpowiedź na sprawę `rdzen` zużywa przebieg do pliku `.cechy`, którego główny przebieg nie zna.
        # Wybór jest nieużyty dopiero wtedy, gdy nie zużył go żaden przebieg.
        nieuzyte = tuple(sprawa for sprawa in wynik.nieuzyte_wybory if sprawa in rdzen.nieuzyte_wybory)
    sprawy = (*wynik.sprawy, *sprawy_cech)
    odmowy = _bez_powtorek((*wynik.odmowy, *odmowy_cech), przeglad.obce, przeglad.nieczytelne)
    brakujace = tuple(sorted({*plan.brakujace, *(modul for _, modul in niegotowe), *cechowe}))
    if not czesciowo and brakujace:
        nowa.unlink(missing_ok=True)
        raise odmowa_niegotowych(brakujace)
    tabele = dowod(kopia, nowa, opisy, przyjete=wynik.przyjete)
    return Raport(
        skrot=skrot,
        zgodny=not odmowy and all(t.zgodna for t in tabele),
        # Bez odpowiedzi na sprawy firma nie ma jeszcze okresów, więc jej moduly nie są znane i raport nie jest pełny.
        pelny=plan.pelny and not niegotowe and not cechowe and not sprawy,
        brakujace_moduly=brakujace,
        niesprawdzone=plan.niegotowe_tabele,
        tabele=tabele,
        kontrole=tuple(s for t in tabele for s in t.sumy),
        sprawy=sprawy,
        przyjete=wynik.przyjete,
        pominiete=(*plan.pominiete, *znikajace, *(klucz for klucz, _ in niegotowe)),
        zmiany=_zmiany_liczenia(nowa, config, moduly, zegar, niepewna=niepewna),
        ostrzezenia=(
            plan.ostrzezenia
            + tuple(
                f"Klucz {klucz} należy do modułu {modul}, który nie jest gotowy, więc nie został przeniesiony."
                for klucz, modul in niegotowe
            )
            + tuple(o.opis for o in wynik.ostrzezenia)
            + tuple(
                f"Suma {s.nazwa} nie zgadza się: przed {s.przed}, po {s.po}."
                for t in tabele
                for s in t.sumy
                if not s.zgodna
            )
            + tuple(
                f"Odpowiedź na sprawę {sprawa}, której nie ma w tym przeniesieniu, nie została użyta."
                for sprawa in nieuzyte
            )
        ),
        odmowy=odmowy,
        wybory=wybory,
    )


def _plan(
    z: Zrodlo,
    nazwy: tuple[str, ...],
    moduly: tuple[str, ...],
    opisy: tuple[OpisModulu, ...],
    *,
    czesciowo: bool,
) -> _Plan:
    wlasciciele = _wlasciciele()
    opisane = {t.stara for opis in opisy for t in opis.tabele}
    pominiete: list[str] = []
    brakujace: set[str] = set()
    ostrzezenia: list[str] = []
    pelny = True
    bez_losu: list[Odmowa] = []
    niegotowe_tabele: list[str] = []
    for tabela in nazwy:
        wlasciciel = wlasciciele.get(tabela)
        if wlasciciel is None:
            bez_losu.append(
                Odmowa(
                    kod="przeniesienie.kolumna_bez_losu",
                    komunikat=f"Tabela {tabela} nie ma właściciela w pliku losów.",
                    co_dalej="Dopisz los tej tabeli w pliku losów, zanim przeniesiesz firmę.",
                )
            )
            continue
        if tabela in opisane:
            continue
        if next(z.wiersze(tabela), None) is None:
            # Pusta tabela nie niesie danych, więc nic nie ginie, nawet gdy moduł jest niegotowy.
            pominiete.append(tabela)
            continue
        if wlasciciel in moduly:
            bez_losu.append(
                Odmowa(
                    kod="przeniesienie.kolumna_bez_losu",
                    komunikat=f"Tabela {tabela} modułu {wlasciciel} ma dane, a nie ma opisu losu.",
                    co_dalej="Dopisz opis tej tabeli w opisie modułu.",
                )
            )
            continue
        brakujace.add(wlasciciel)
        pominiete.append(tabela)
        niegotowe_tabele.append(tabela)
        pelny = False
        ostrzezenia.append(
            f"Moduł {wlasciciel} nie jest gotowy, więc tabela {tabela} z danymi nie została przeniesiona."
        )
    for opis in opisy:
        for t in opis.tabele:
            for kolumna, typ in t.kolumny.items():
                if typ is not TypKolumny.KLUCZ_NIEGOTOWY:
                    continue
                liczba = _liczba_wartosci(z, t.stara, kolumna)
                if liczba == 0:
                    continue
                nowe = ", ".join(t.nowe)
                # Moduł z losu tabeli nazywa się w komunikacie, gdy nie jest w budowie, a dane tej tabeli są w kopii.
                owca = wlasciciele[t.stara]
                kto = f"modułu {owca}" if owca not in moduly else "modułu"
                if owca not in moduly:
                    brakujace.add(owca)
                if not czesciowo:
                    raise Odmowa(
                        kod="przeniesienie.modul_niegotowy",
                        komunikat=(
                            f"Kolumna {t.stara}.{kolumna} ma dane {kto}, który nie jest gotowy: "
                            f"liczba wierszy {liczba} (tabele {nowe})."
                        ),
                        co_dalej="Przenieś firmę, gdy moduł wskazany przez tę kolumnę będzie gotowy.",
                    )
                pelny = False
                ostrzezenia.append(
                    f"Kolumna {t.stara}.{kolumna} ma dane {kto}, który nie jest gotowy: liczba wierszy {liczba} "
                    f"(tabele {nowe}), więc ich wskazania nie zostały przeniesione."
                )
    return _Plan(
        pominiete=tuple(pominiete),
        brakujace=tuple(sorted(brakujace)),
        ostrzezenia=tuple(ostrzezenia),
        pelny=pelny,
        niegotowe_tabele=tuple(niegotowe_tabele),
        bez_losu=bez_losu[0] if bez_losu else None,
    )


def _z_lista_modulow(odmowa: Odmowa, moduly: tuple[str, ...]) -> Odmowa:
    """Odmowa bez losu z poprzedzoną listą niegotowych modułów, bo ta lista jest pierwsza w raporcie."""
    if not moduly:
        return odmowa
    return Odmowa(
        kod=odmowa.kod,
        komunikat="Niegotowe moduły: " + ", ".join(moduly) + ". " + odmowa.komunikat,
        co_dalej=odmowa.co_dalej,
    )


def odmowa_niegotowych(moduly: tuple[str, ...], tabele: tuple[str, ...] = ()) -> Odmowa:
    """Jedna odmowa na wszystkie niegotowe moduły firmy, bo przeniesienie czeka na komplet.

    `tabele` to tabele z danymi, które te moduły niosą, więc użytkownik widzi, skąd bierze się braki.
    """
    komunikat = "Niegotowe moduły: " + ", ".join(moduly)
    if tabele:
        komunikat += " (z danymi w tabelach: " + ", ".join(tabele) + ")"
    return Odmowa(
        kod="przeniesienie.modul_niegotowy",
        komunikat=komunikat + ".",
        co_dalej="Firma zostaje w starym programie, dopóki wszystkie jej moduły nie będą gotowe.",
    )


def _liczba_wartosci(z: Zrodlo, tabela: str, kolumna: str) -> int:
    return sum(1 for wiersz in z.wiersze(tabela) if wiersz[kolumna] is not None)


def _wlasciciele() -> dict[str, str]:
    wynik: dict[str, str] = {}
    # Pierwszy wiersz to nagłówek: stara|los|nowa|modul|powod.
    for wiersz in LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:]:
        kolumny = wiersz.split("|")
        if len(kolumny) != 5:
            raise ValueError(f"Zły wiersz w {LOS_TABEL.name}: {wiersz}")
        wynik[kolumny[0]] = kolumny[3]
    return wynik


def _klucze_niegotowych(konfiguracja: Mapping[str, object], moduly: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    """Klucze z losem `modul:<nazwa>`, których wartość jest w kopii, a moduł nie jest w budowie: (klucz, moduł)."""
    dane = _splaszcz(konfiguracja)
    wynik: list[tuple[str, str]] = []
    for linia in LOS_KONFIGURACJI.read_text(encoding="utf-8").splitlines()[1:]:
        klucz, los, *_ = linia.split("\t")
        if los.startswith(_PREFIKS_MODULU) and klucz in dane:
            modul = los.removeprefix(_PREFIKS_MODULU)
            if modul not in moduly:
                wynik.append((klucz, modul))
    return tuple(wynik)


def _znikajace_klucze(konfiguracja: Mapping[str, object]) -> tuple[str, ...]:
    # Klucz z losem `znika` nie wchodzi do nowej bazy, więc raport wymienia go wśród pominiętych.
    dane = _splaszcz(konfiguracja)
    wynik: list[str] = []
    for linia in LOS_KONFIGURACJI.read_text(encoding="utf-8").splitlines()[1:]:
        klucz, los, *_ = linia.split("\t")
        if los == "znika" and klucz in dane:
            wynik.append(klucz)
    return tuple(wynik)


def _klucze_firmowe() -> frozenset[str]:
    wynik: set[str] = set()
    for linia in LOS_KONFIGURACJI.read_text(encoding="utf-8").splitlines()[1:]:
        klucz, los, *_ = linia.split("\t")
        if los == "firma":
            wynik.add(klucz)
    return frozenset(wynik)


def _splaszcz(dane: Mapping[str, object], przedrostek: str = "") -> dict[str, object]:
    wynik: dict[str, object] = {}
    for klucz, wartosc in dane.items():
        pelny = f"{przedrostek}.{klucz}" if przedrostek else klucz
        if isinstance(wartosc, Mapping):
            wynik.update(_splaszcz(wartosc, pelny))
        else:
            wynik[pelny] = wartosc
    return wynik


def _firmowa_konfiguracja(konfiguracja: Mapping[str, object]) -> dict[str, object]:
    # Ścieżki, sekrety i kopie należą do komputera. Ich zmiana nie zmienia tego, co firma ma w księgach.
    firmowe = _klucze_firmowe()
    return {klucz: wartosc for klucz, wartosc in _splaszcz(konfiguracja).items() if klucz in firmowe}


def _skrot(z: Zrodlo, nazwy: tuple[str, ...], wybory: tuple[WyborSprawy, ...]) -> str:
    # Skrót obejmuje stan, z którego zbudowano raport, więc zmiana któregokolwiek składnika go unieważnia.
    ladunek = {
        "wersja": eliczydlo.__version__,
        "konfiguracja": _firmowa_konfiguracja(z.konfiguracja),
        "tabele": {tabela: skrot_tabeli(z.polaczenie, tabela) for tabela in nazwy if tabela not in _BEZ_SKROTU},
        "wybory": sorted((w.sprawa, w.wybor) for w in wybory),
    }
    tekst = json.dumps(ladunek, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()


def _ladowanie(
    z: Zrodlo,
    nowa: Path,
    moduly: tuple[str, ...],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> WynikLadowania:
    conn = baza.otworz(nowa)
    try:
        baza.migruj(conn, teraz=zegar.teraz())
        # PRAGMA nie działa w transakcji, więc klucze obce wyłączamy przed nią. Dokument ładuje się po wierszach,
        # które na niego wskazują. Naruszenia po załadowaniu zgłasza zaladuj jako odmowy.
        conn.execute("PRAGMA foreign_keys = OFF")
        # Cała kopia idzie jednym zapisem, żeby po przerwaniu nie zostało pół bazy.
        conn.execute("BEGIN IMMEDIATE")
        wynik = zaladuj(z, conn, moduly, wybory, zegar)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()
        nowa.unlink(missing_ok=True)
        raise
    conn.close()
    return wynik


_KOD_OBCY_PODMIOT = "przeniesienie.obcy_podmiot"
# Jedna rada dla każdej odmowy obcego podmiotu. Zapis może być własny z błędnym oznaczeniem firmy,
# więc rada nie każe go usuwać. Moduły importują ją stąd, a budowa nie importuje modułów, więc nie ma cyklu.
CO_DALEJ_OBCY_PODMIOT = (
    "Najpierw zrób kopię starej bazy. Sprawdź, czy wskazany zapis jest Twój, czy cudzy. "
    "Jeśli jest Twój, popraw w nim oznaczenie firmy. Jeśli jest cudzy, przenieś go do bazy tamtej firmy. "
    "Potem ponów przeniesienie."
)


@dataclass(frozen=True, slots=True)
class _Przeglad:
    """Wiersze z kolumnami ENTITY_ID: cudzy podmiot i zapis, którego nie da się odczytać."""

    # Tabela i wiersze cudzego podmiotu.
    obce: Mapping[str, tuple[Pochodzenie, ...]]
    # Wiersze, których ENTITY_ID nie jest tekstem w UTF-8. Każdy dostaje odmowę z tabelą i numerem wiersza.
    nieczytelne: tuple[OdmowaPrzeniesienia, ...]


def _entity_podmiotu(z: Zrodlo) -> str | None:
    wiersz = next(iter(z.wiersze("podmiot")), None)
    if wiersz is None:
        return None
    try:
        return odczyt.tekst(wiersz["entity_id"])
    except odczyt.ZlaWartosc:
        # Bez identyfikatora podmiotu nie wiadomo, czyje są pozostałe wiersze, więc odmowa idzie przed ładowaniem.
        raise Odmowa(
            kod=odczyt.KOD_ZLA_WARTOSC,
            komunikat=(
                f"Wiersz podmiot nr {wiersz['id']!r} ma identyfikator podmiotu, którego nie da się odczytać jako tekst "
                "w UTF-8. Bez niego nie wiadomo, czyje są pozostałe wiersze."
            ),
            co_dalej="Popraw identyfikator podmiotu w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
        ) from None


def _przeglad_entity(z: Zrodlo, opisy: tuple[OpisModulu, ...]) -> _Przeglad:
    """Wiersze starej bazy z cudzym podmiotem albo z nieczytelnym ENTITY_ID, po kolumnach ENTITY_ID z opisów.

    Nowa baza ma jednego podmiotu (`podmiot` ma CHECK id = 1), więc cudzy wiersz nie może się tam przenieść.
    Pusty identyfikator nie niesie informacji. Bez wiersza `podmiot` nie ma z czym porównać, więc cudzych nie ma,
    ale nieczytelny zapis zgłasza się zawsze, bo to błąd danych. Wiersz nieczytelny nie liczy się ani do swoich,
    ani do cudzych, bo nie wiadomo, czyj jest.
    """
    podmiot = _entity_podmiotu(z)
    obce: dict[str, tuple[Pochodzenie, ...]] = {}
    nieczytelne: list[OdmowaPrzeniesienia] = []
    przejrzane: set[str] = set()
    for opis in opisy:
        for tabela in opis.tabele:
            kolumny = tuple(k for k, typ in tabela.kolumny.items() if typ is TypKolumny.ENTITY_ID)
            # Tabela bez kolumny ENTITY_ID nie jest tu czytana, więc jej brak w schemacie nie ma znaczenia.
            # Tabela z kilku opisów wchodzi raz, żeby jej wiersz nie dostał dwóch odmów.
            if not kolumny or tabela.stara in przejrzane:
                continue
            przejrzane.add(tabela.stara)
            cudze: list[Pochodzenie] = []
            for w in z.wiersze(tabela.stara):
                pochodzenie = Pochodzenie(tabela.stara, _stare_id(w, tabela.klucz))
                wartosci: list[str | None] = []
                nieczytelna: str | None = None
                for kolumna in kolumny:
                    try:
                        wartosci.append(odczyt.tekst(w[kolumna]))
                    except odczyt.ZlaWartosc:
                        nieczytelna = kolumna
                        break
                if nieczytelna is not None:
                    nieczytelne.append(_nieczytelny_entity(pochodzenie, nieczytelna))
                elif podmiot is not None and any(_obcy(wartosc, podmiot) for wartosc in wartosci):
                    cudze.append(pochodzenie)
            if cudze:
                obce[tabela.stara] = tuple(cudze)
    return _Przeglad(obce=obce, nieczytelne=tuple(nieczytelne))


def _nieczytelny_entity(pochodzenie: Pochodzenie, kolumna: str) -> OdmowaPrzeniesienia:
    return OdmowaPrzeniesienia(
        kod=odczyt.KOD_ZLA_WARTOSC,
        zrodla=(pochodzenie,),
        opis=(
            f"Wiersz {pochodzenie.stara_tabela} nr {pochodzenie.stare_id}: pole {kolumna} nie jest tekstem w UTF-8, "
            "więc nie wiadomo, czyj jest wiersz. Raport nie jest zgodny, dopóki wiersz nie jest poprawny."
        ),
        co_dalej="Popraw ten wiersz w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian.",
    )


def _obcy(wartosc: str | None, podmiot: str) -> bool:
    return bool(wartosc) and wartosc != podmiot


def _stare_id(w: Mapping[str, int | float | str | bytes | None], klucz: tuple[str, ...]) -> str:
    # Ten sam zapis co w dowodzie i w `przeniesienie_id`: jedna kolumna jako tekst, wiele jako lista JSON.
    if len(klucz) == 1:
        return _tekst_klucza(w[klucz[0]])
    return json.dumps([_tekst_klucza(w[k]) for k in klucz], ensure_ascii=False)


def _tekst_klucza(wartosc: int | float | str | bytes | None) -> str:
    return "NULL" if wartosc is None else str(wartosc)


def _bez_powtorek(
    odmowy: tuple[OdmowaPrzeniesienia, ...],
    obce: Mapping[str, tuple[Pochodzenie, ...]],
    nieczytelne: tuple[OdmowaPrzeniesienia, ...] = (),
) -> tuple[OdmowaPrzeniesienia, ...]:
    """Odmowy modułów i kontroli ENTITY_ID bez dwóch odmów na ten sam wiersz.

    Wpłaty, czynności i wpisy dziennika moduły odmawiają same, po wierszu, więc ich wierszy tu nie zgłasza się drugi raz.
    Pozostałe tabele dostają jedną odmowę z nazwą tabeli i liczbą wierszy.
    Wiersz z nieczytelnym ENTITY_ID, który moduł już odrzucił z jakiegokolwiek powodu, nie dostaje drugiej odmowy.
    """
    pokryte = {(z.stara_tabela, z.stare_id) for o in odmowy if o.kod == _KOD_OBCY_PODMIOT for z in o.zrodla}
    nowe: list[OdmowaPrzeniesienia] = []
    for tabela, wiersze in obce.items():
        reszta = tuple(z for z in wiersze if (z.stara_tabela, z.stare_id) not in pokryte)
        if reszta:
            nowe.append(
                OdmowaPrzeniesienia(
                    kod=_KOD_OBCY_PODMIOT,
                    zrodla=reszta,
                    opis=f"Tabela {tabela} ma zapisy innego podmiotu niż przenoszony, liczba wierszy: {len(reszta)}.",
                    co_dalej=CO_DALEJ_OBCY_PODMIOT,
                )
            )
    odmowane = {(z.stara_tabela, z.stare_id) for o in odmowy for z in o.zrodla}
    nowe.extend(o for o in nieczytelne if not any((z.stara_tabela, z.stare_id) in odmowane for z in o.zrodla))
    return (*odmowy, *nowe)


_OSOBA_BUDOWY = "przeniesienie"


def _kontrole_modulu(modul: str) -> tuple[KontrolaLiczenia, ...]:
    # Moduł bez kontroli nie ma atrybutu, a pusta krotka znaczy, że nie ma czego pokazać.
    mod = importlib.import_module(f"eliczydlo.przeniesienie.moduly.{modul}")
    wynik: object = getattr(mod, "KONTROLE_LICZENIA", ())
    if not isinstance(wynik, tuple) or not all(isinstance(k, KontrolaLiczenia) for k in wynik):
        raise ValueError(f"KONTROLE_LICZENIA modułu {modul} musi być krotką KontrolaLiczenia.")
    return cast(tuple[KontrolaLiczenia, ...], wynik)


def _firma_nowej(nowa: Path) -> Firma:
    with closing(baza.otworz(nowa, tylko_odczyt=True)) as conn:
        return wczytaj_firme(conn)


# Pierwszy wpis P1 to moduły stałe, wymagane przez każdą firmę bez względu na cechy.
_STALE_MODULY = gotowosc.WYMAGANIA[0][1]


def _stale_brakujace() -> tuple[str, ...]:
    # Moduły stałe z P1 są potrzebne każdej firmie, więc te, które nie są gotowe, są brakujące zawsze.
    gotowe = {wpis.modul for wpis in gotowosc.GOTOWE if wpis.gdy == Gdy()}
    return tuple(modul for modul in _STALE_MODULY if modul not in gotowe)


# Kody odczytu firmy, które przy niepewnej firmie znaczą tyle samo: firma jest nieznana.
_BRAKI_FIRMY = ("firma.brak", "firma.brak_nazwy")


def _brakujace_cech(
    nowa: Path, niepuste: frozenset[str], moduly: tuple[str, ...], niepewna: bool
) -> tuple[str, ...]:
    try:
        firma: Firma | None = _firma_nowej(nowa)
    except Odmowa as blad:
        # Podmiot zapisuje moduł rdzen. Bez rdzen w budowie firmy nie ma, więc firma jest nieznana.
        # Przy sprawie albo odmowie brak podmiotu albo nazwy to skutek tej sprawy albo odmowy, a nie błąd budowy.
        if niepewna and blad.kod in _BRAKI_FIRMY:
            firma = None
        elif blad.kod != "firma.brak" or "rdzen" in moduly:
            raise
        else:
            firma = None
    if firma is None or not firma.okresy:
        # Okresy firmy czyta się z tabel modułów w budowie, a bez nich cech nie ma. Stałe moduły idą do braków.
        return _stale_brakujace()
    return gotowosc.brakujace(firma, niepuste)


def _brakujace_z_rdzenia(
    kopia: Path,
    config: Path,
    nowa: Path,
    niepuste: frozenset[str],
    wybory: tuple[WyborSprawy, ...],
    zegar: Zegar,
) -> tuple[tuple[str, ...], WynikLadowania]:
    """Moduły wymagane przez cechy firmy, gdy `rdzen` nie jest w budowie, i wynik przebiegu `rdzen`.

    `rdzen` buduje się do pliku roboczego obok nowej bazy, tylko po to, żeby odczytać firmę.
    Plik jest usuwany po odczycie, a nowa baza nie zmienia się.
    """
    robocza = nowa.with_name(nowa.name + ".cechy")
    robocza.unlink(missing_ok=True)
    z = otworz_kopie(kopia, config)
    try:
        wynik = _ladowanie(z, robocza, ("rdzen",), wybory, zegar)
    finally:
        z.zamknij()
    try:
        firma: Firma | None = _firma_nowej(robocza)
    except Odmowa as blad:
        if blad.kod not in _BRAKI_FIRMY:
            raise
        firma = None
    finally:
        robocza.unlink(missing_ok=True)
    if firma is None or not firma.okresy:
        return _stale_brakujace(), wynik
    return gotowosc.brakujace(firma, niepuste), wynik


def _zmiany_liczenia(
    nowa: Path, config: Path, moduly: tuple[str, ...], zegar: Zegar, *, niepewna: bool
) -> tuple[ZmianaLiczenia, ...]:
    kontrole = {modul: _kontrole_modulu(modul) for modul in moduly}
    # Bez żadnej kontroli nie trzeba otwierać nowej bazy ani budować kontekstu.
    if not any(kontrole.values()):
        return ()
    # Spis modułów ciągnie operacje przeniesienia, które importują tę budowę, więc import zostaje w funkcji.
    from eliczydlo.moduly import spis

    with closing(baza.otworz(nowa, tylko_odczyt=True)) as conn:
        try:
            firma = wczytaj_firme(conn)
        except Odmowa as blad:
            # Przy sprawie albo odmowie firma bez podmiotu albo nazwy jest nieznana, więc zmian liczenia nie ma jak policzyć.
            if not (niepewna and blad.kod in _BRAKI_FIRMY):
                raise
            return ()
        kontekst = Kontekst(
            conn=conn,
            zegar=zegar,
            przepisy=zbior.wczytaj(),
            firma=firma,
            wykonawca=Wykonawca(osoba=_OSOBA_BUDOWY, wejscie=Wejscie.CLI),
            porty=Porty.zabronione(),
            config=config,
            katalog_plikow=nowa.parent,
            zrodla_zobowiazan=spis.zrodla_zobowiazan(),
            zrodla_terminow=spis.zrodla_terminow(),
            zrodla_spraw=spis.zrodla_spraw(),
            id_polecenia=None,
        )
        return _zmiany(firma, kontekst, moduly, kontrole, gotowosc.GOTOWE)


def _zmiany(
    firma: Firma,
    kontekst: Kontekst,
    moduly: tuple[str, ...],
    kontrole: Mapping[str, tuple[KontrolaLiczenia, ...]],
    gotowe: tuple[gotowosc.Gotowosc, ...],
) -> tuple[ZmianaLiczenia, ...]:
    """Wyniki kontroli modułów, których gotowość pasuje do cech firmy.

    Moduł bez dopasowanych cech nie jest wołany. Z wyników zostają te okresy, których cechy
    pasują do gotowości. Cechy są z dnia początku okresu wyniku.
    """
    wynik: list[ZmianaLiczenia] = []
    for modul in moduly:
        gdy = tuple(wpis.gdy for wpis in gotowe if wpis.modul == modul)
        if not any(g.pasuje(okres.cechy) for okres in firma.okresy for g in gdy):
            continue
        for kontrola in kontrole.get(modul, ()):
            wyniki = tuple(
                w for w in kontrola.funkcja(kontekst) if _pasuje_do_okresu(firma, gdy, w.okres.od)
            )
            if wyniki:
                wynik.append(ZmianaLiczenia(modul=modul, pole=kontrola.pole, wyniki=wyniki))
    return tuple(wynik)


def _pasuje_do_okresu(firma: Firma, gdy: tuple[Gdy, ...], dzien: date) -> bool:
    cechy = next((okres.cechy for okres in firma.okresy if okres.okno.zawiera(dzien)), None)
    return cechy is not None and any(g.pasuje(cechy) for g in gdy)
