"""Przemieszczenie własnych towarów między państwami UE i magazyn call-off stock wysłany z Polski.

Przemieszczenie nie ma faktury, więc jego dowodem jest dokument WEW (numer
`WEW/RRRR/NNNN`, wspólna numeracja z `rejestr_vat_wewnetrzny`). Rodzaje:

- `wdt`: wysyłka towaru z Polski do innego państwa UE, art. 13 ust. 3 ustawy o VAT.
  To WDT 0 % (K_21) i pozycja VAT-UE grupy 1 z numerem VAT UE podatnika w tamtym państwie.
  Podstawa to cena nabycia albo koszt wytworzenia (art. 29a ust. 3). Obowiązek podatkowy
  przypada 15. dnia następnego miesiąca (art. 20 ust. 1), bo nie ma faktury.
- `wnt`: powrót własnego towaru z innego państwa UE, art. 11 ust. 1. Podstawa idzie do
  K_23, VAT należny do K_24, a przy prawie do odliczenia naliczony do K_42/K_43 (pełnym albo
  częściowym z proporcją, art. 90). To pozycja
  VAT-UE grupy 2. Obowiązek jak przy WDT (art. 20 ust. 5).
- `wylaczenie`: przemieszczenie, które nie jest WDT (art. 13 ust. 4 pkt 6–8), np. czasowe
  wysłanie towaru do naprawy i powrót. Nie ma kwot ani VAT-UE, jest tylko ewidencja z art.
  109 ust. 9, 9a, 10 i 10a z datą powrotu. Pkt 8 obejmuje użycie najwyżej przez 24 miesiące.

Magazyn call-off wysłany z Polski (art. 13h–13l): wysyłka jest ewidencjonowana (art.
109 ust. 11c). Zdarzenia wysyłki przed terminem:

- `przejecie` (art. 13i): nabywca przejął towar w terminie 12 miesięcy, całość albo część
  wartości. WDT z art. 13 ust. 1 wykazuje faktura sprzedaży, a program zmniejsza tylko
  pozostałą wartość wysyłki.
- `powrot` (art. 13l ust. 2): towar (całość albo część wartości) wrócił do Polski i jest
  zarejestrowany w ewidencji. Zmniejsza pozostałą wartość wysyłki bez WDT.
- `ustanie` (art. 13k): warunki przestały być spełnione przed terminem dla towaru (całości
  albo części wartości): zbycie innemu podmiotowi, dalsza wysyłka, utrata, kradzież, zniszczenie.
  WDT z art. 13 ust. 3 powstaje dnia zdarzenia, za tę część. Reszta wysyłki zostaje otwarta.

Wysyłka jest zamknięta dopiero, gdy pozostała wartość spadnie do zera.

Po terminie bez przejęcia, powrotu i ustania `rozlicz` (art. 13l ust. 1) wpisuje WDT z art. 13
ust. 3 dnia następnego po terminie.

Zastąpienie nabywcy (art. 13j) jest poza zakresem programu: wysyłka nie zmienia nabywcy.

Kwoty są Decimal z groszami. Zaokrąglenie VAT z WNT jest half-up do grosza, jak w rejestrze.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.faktury.model import prefiks_vat_ue
from eliczydlo.podatki.momenty import obowiazek_bez_faktury, okres_miesieczny
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.rejestr_vat.import_uslug import KRAJE_UE
from eliczydlo.rejestr_vat.wewnetrzny import nastepny_dowod_wew

RODZAJE: tuple[str, ...] = ("wdt", "wnt", "wylaczenie")
STAWKI: tuple[str, ...] = ("23", "8", "5")
PRAWA_DO_ODLICZENIA: tuple[str, ...] = ("pelne", "czesciowe", "brak")
#: Wyłączenia z art. 13 ust. 4, które program obsługuje dokumentem WEW z ewidencją.
#: Pozostałe pkt (instalacja, eksport, WDT z faktury, sprzedaż na odległość) idą fakturą.
PUNKTY_WYLACZEN: dict[str, str] = {
    "6": "art. 13 ust. 4 pkt 6",
    "7": "art. 13 ust. 4 pkt 7",
    "8": "art. 13 ust. 4 pkt 8",
}
#: Etykiety wyboru punktu dla okna i strony, z treści ustawy: pkt 6 to wycena albo prace na towarze, pkt 7 to
#: czasowe używanie w celu świadczenia usług przez podatnika, pkt 8 to czasowe używanie przez tego podatnika
#: do 24 miesięcy, pod warunkiem że import byłby zwolniony od cła. Jedno źródło dla obu klientów.
OPISY_PUNKTOW_WYLACZEN: tuple[tuple[str, str], ...] = (
    ("6", "Pkt 6: wycena albo prace na towarze"),
    ("7", "Pkt 7: czasowe używanie w celu świadczenia usług przez podatnika"),
    ("8", "Pkt 8: czasowe używanie przez podatnika do 24 miesięcy (zwolnienie z cła przy imporcie)"),
)
#: Powody ustania warunków call-off przed terminem (art. 13k ust. 2–4), z podstawą do opisu WDT.
POWODY_USTANIA: dict[str, str] = {
    "zbycie": "art. 13k ust. 2",
    "dalsza-wysylka": "art. 13k ust. 3",
    "utrata": "art. 13k ust. 4",
}
#: Kolumny JPK przemieszczenia, w kolejności INSERT. Rodzaj wypełnia tylko swoje (reszta NULL).
_KOLUMNY_KWOT: tuple[str, ...] = ("k_21", "k_23", "k_24", "k_42", "k_43")

_GROSZ = Decimal("0.01")
#: Numer VAT UE bez prefiksu kraju ma w VAT-UE najwyżej 12 znaków (CHECK w `vat_ue_informacja_pozycja`).
_NR_VAT_UE = re.compile(r"[A-Z]{2}[A-Z0-9]{2,12}")
_KOD = "rejestr_vat.przemieszczenie"


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _odmowa(tekst: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(tekst, kod=_KOD)


def _kraj_ue(kraj: str) -> str:
    kod = (kraj or "").strip().upper()
    if kod == "PL" or kod not in KRAJE_UE:
        raise _odmowa(
            f"Kraj {kraj!r} nie jest państwem członkowskim UE innym niż Polska. "
            "Przemieszczenie między państwami UE wymaga kodu takiego jak DE albo FR."
        )
    return kod


def _kraj_z_prefiksu(nr_vat: str) -> str:
    """Kod kraju UE z prefiksu numeru VAT UE. Grecja ma prefiks EL przy kodzie GR."""
    prefiks = (nr_vat or "").strip().upper()[:2]
    for kod in sorted(KRAJE_UE):
        if kod != "PL" and prefiks_vat_ue(kod) == prefiks:
            return kod
    raise _odmowa(f"Prefiks {prefiks!r} numeru VAT UE nie należy do państwa członkowskiego UE innego niż Polska.")


def _nr_vat_kraju(kraj: str, nr_vat: str, pole: str) -> str:
    """Numer VAT UE musi mieć prefiks kraju, którego dotyczy (DE…, dla Grecji EL…), a po prefiksie
    najwyżej 12 znaków, bo tyle mieści VAT-UE."""
    nr = (nr_vat or "").strip().upper().replace(" ", "")
    if not _NR_VAT_UE.fullmatch(nr):
        raise _odmowa(f"{pole}: {nr_vat!r} nie wygląda na numer VAT UE: prefiks kraju i od 2 do 12 znaków.")
    if not nr.startswith(prefiks_vat_ue(kraj)):
        raise _odmowa(
            f"{pole}: numer {nr} nie ma prefiksu {prefiks_vat_ue(kraj)}, a kraj to {kraj}. "
            "Numer VAT UE musi być z tego państwa."
        )
    return nr


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    """Ten sam dzień w miesiącu docelowym. Dnia, którego w tym miesiącu nie ma, to
    ostatni dzień miesiąca docelowego."""
    licznik = dzien.month - 1 + miesiace
    rok = dzien.year + licznik // 12
    miesiac = licznik % 12 + 1
    ostatni = calendar.monthrange(rok, miesiac)[1]
    return date(rok, miesiac, min(dzien.day, ostatni))


def termin_przejecia(data_wprowadzenia: date) -> date:
    """Ostatni dzień 12 miesięcy od wprowadzenia do magazynu (art. 13i). Dzień
    wprowadzenia nie wlicza się do terminu, więc termin kończy się w dniu o tym
    samym numerze co wprowadzenie, po 12 miesiącach."""
    return _dodaj_miesiace(data_wprowadzenia, 12)


def _dzisiaj() -> date:
    """Dzień, na który program sprawdza, czy zdarzenie już nastąpiło. Testy podmieniają go, bo ich
    daty leżą w przyszłości względem zegara maszyny."""
    return date.today()


def konwersja_call_off(termin: date) -> date:
    """Dzień WDT z art. 13 ust. 3 po nieprzejęciu towaru (art. 13l ust. 1): dzień
    następny po upływie terminu."""
    return termin + timedelta(days=1)


@dataclass(frozen=True)
class DokumentPrzemieszczenia:
    """Zwalidowane przemieszczenie gotowe do zapisu. `kwoty` to pusta mapa dla
    wylaczenia, a `powod_braku_vat` mówi, dlaczego przemieszczenie nie jest WDT."""

    rodzaj: str
    podstawa: str
    data: date
    kraj: str
    nr_vat_ue: str | None
    wartosc: Decimal
    stawka: str | None
    prawo_do_odliczenia: str | None
    data_powrotu: date | None
    podatek: Decimal = Decimal("0")
    kwoty: dict[str, Decimal] = field(default_factory=dict)
    powod_braku_vat: str | None = None
    #: Opis i ilość towaru: wymagane tylko dla wyłączenia (art. 109 ust. 9 ustawy o VAT).
    opis: str | None = None
    ilosc: str | None = None
    #: WDT dnia ustania wyłączenia (art. 13 ust. 5): obowiązek w dniu ustania, nie 15. dnia następnego miesiąca.
    ustanie: bool = False
    #: Proporcja art. 90 przy WNT z częściowym prawem do odliczenia (0 < p < 1); `None` w pozostałych przypadkach.
    proporcja: Decimal | None = None

    @property
    def okres(self) -> str:
        """Okres JPK i VAT-UE. WDT i WNT bez faktury: obowiązek podatkowy z art. 20 (15. dzień następnego
        miesiąca), nie dzień przemieszczenia. Wyłączenie nie ma obowiązku, więc zostaje miesiąc ruchu.
        WDT z ustania wyłączenia ma obowiązek w dniu ustania (art. 20 ust. 4), więc okres to miesiąc tego dnia."""
        if self.rodzaj == "wylaczenie" or self.ustanie:
            return okres_miesieczny(self.data)
        return okres_miesieczny(obowiazek_bez_faktury(self.data))


def przygotuj(
    *,
    rodzaj: str,
    data: date,
    kraj: str,
    wartosc: Decimal,
    nr_vat_ue: str | None = None,
    stawka: str | None = None,
    prawo_do_odliczenia: str | None = None,
    proporcja: Decimal | None = None,
    punkt: str | None = None,
    data_powrotu: date | None = None,
    opis: str | None = None,
    ilosc: str | None = None,
) -> DokumentPrzemieszczenia:
    """Waliduje przemieszczenie i liczy kwoty K_xx. Brak danych, których przepis wymaga
    (numer VAT UE, stawka, prawo do odliczenia, punkt art. 13 ust. 4), to odmowa, nie
    wartość domyślna."""
    if rodzaj not in RODZAJE:
        raise _odmowa(f"Nieznany rodzaj przemieszczenia {rodzaj!r}. Dopuszczone: {', '.join(RODZAJE)}.")
    kod_kraju = _kraj_ue(kraj)
    if wartosc <= 0:
        raise _odmowa("Wartość (cena nabycia albo koszt wytworzenia) musi być większa od zera.")
    wartosc = _zaokr(wartosc)
    if data_powrotu is not None and data_powrotu < data:
        raise _odmowa("Data powrotu nie może być wcześniejsza niż data przemieszczenia.")
    if data_powrotu is not None and data_powrotu > _dzisiaj():
        raise _odmowa(
            "Data powrotu nie może być w przyszłości: planowany powrót nie jest powrotem. "
            "Wpisz wyłączenie bez daty i uzupełnij ją, gdy towar wróci (`rejestr-vat wylaczenie powrot`)."
        )

    if rodzaj == "wylaczenie":
        if punkt is None:
            raise _odmowa(
                "Podaj punkt art. 13 ust. 4, na podstawie którego towar nie jest WDT: "
                f"{', '.join(PUNKTY_WYLACZEN)}."
            )
        if punkt not in PUNKTY_WYLACZEN:
            raise _odmowa(
                f"Przemieszczenie z art. 13 ust. 4 pkt {punkt} nie idzie dokumentem WEW. "
                "Dopuszczone: pkt 6, 7 i 8. Pozostałe przypadki wykazuje się fakturą."
            )
        if nr_vat_ue is not None or stawka is not None or prawo_do_odliczenia is not None or proporcja is not None:
            raise _odmowa("Wyłączenie z art. 13 ust. 4 nie ma numeru VAT UE, stawki, prawa do odliczenia ani proporcji.")
        opis_tekst = (opis or "").strip()
        ilosc_tekst = (ilosc or "").strip()
        if not opis_tekst or not ilosc_tekst:
            raise _odmowa(
                "Wyłączenie wymaga opisu towaru i jego ilości: ewidencja z art. 109 ust. 9 ustawy o VAT ma "
                "pozwalać na identyfikację towaru. Podaj obie wartości."
            )
        if punkt == "8" and data_powrotu is not None and data_powrotu > _dodaj_miesiace(data, 24):
            raise _odmowa(
                "Pkt 8 obejmuje czasowe użycie najwyżej przez 24 miesiące (art. 13 ust. 4 pkt 8 ustawy o VAT). "
                f"Powrót {data_powrotu.isoformat()} jest później niż {_dodaj_miesiace(data, 24).isoformat()}, "
                "więc to nie jest wyłączenie: towar wykazuje się jako WDT (art. 13 ust. 3)."
            )
        return DokumentPrzemieszczenia(
            rodzaj=rodzaj,
            podstawa=PUNKTY_WYLACZEN[punkt],
            data=data,
            kraj=kod_kraju,
            nr_vat_ue=None,
            wartosc=wartosc,
            stawka=None,
            prawo_do_odliczenia=None,
            data_powrotu=data_powrotu,
            powod_braku_vat=(
                f"Przemieszczenie z {PUNKTY_WYLACZEN[punkt]} nie jest WDT, bo towar ma wrócić "
                "do Polski (ewidencja z art. 109 ust. 9 i 10 albo 9a i 10a ustawy o VAT)."
            ),
            opis=opis_tekst,
            ilosc=ilosc_tekst,
        )

    if punkt is not None or data_powrotu is not None or opis is not None or ilosc is not None:
        raise _odmowa("Punkt art. 13 ust. 4, data powrotu, opis i ilość dotyczą tylko wyłączenia.")
    if not nr_vat_ue:
        raise _odmowa(
            "Podaj numer VAT UE podatnika w tym państwie (WDT i WNT: art. 100 ust. 1 pkt 1 i 2 "
            "ustawy o VAT)."
        )
    nr = _nr_vat_kraju(kod_kraju, nr_vat_ue, "Numer VAT UE")

    if rodzaj == "wdt":
        if stawka is not None or prawo_do_odliczenia is not None or proporcja is not None:
            raise _odmowa("WDT z art. 13 ust. 3 ma stawkę 0 % i nie ma prawa do odliczenia ani proporcji.")
        return DokumentPrzemieszczenia(
            rodzaj=rodzaj,
            podstawa="art. 13 ust. 3",
            data=data,
            kraj=kod_kraju,
            nr_vat_ue=nr,
            wartosc=wartosc,
            stawka=None,
            prawo_do_odliczenia=None,
            data_powrotu=None,
            kwoty={"k_21": wartosc},
        )

    # WNT z art. 11 ust. 1: stawka krajowa na towarze i wybór prawa do odliczenia.
    if stawka not in STAWKI:
        raise _odmowa(f"WNT wymaga stawki krajowej 23, 8 albo 5 %, dostałem {stawka!r}.")
    if prawo_do_odliczenia not in PRAWA_DO_ODLICZENIA:
        raise _odmowa("Podaj, czy przysługuje prawo do odliczenia VAT z tego WNT: pelne, czesciowe albo brak.")
    if prawo_do_odliczenia == "czesciowe":
        if proporcja is None or not (Decimal("0") < proporcja < Decimal("1")):
            raise _odmowa(
                "Częściowe prawo do odliczenia przy WNT wymaga proporcji w przedziale (0, 1) z art. 90 ustawy o VAT, "
                "np. 0,6 dla 60 %. Dla 0 wybierz brak, dla 1 pełne. Nic nie zapisano."
            )
    elif proporcja is not None:
        raise _odmowa("Proporcja ma sens wyłącznie przy częściowym prawie do odliczenia.")
    podatek = _zaokr(wartosc * Decimal(stawka) / Decimal("100"))
    kwoty = {"k_23": wartosc, "k_24": podatek}
    if prawo_do_odliczenia == "pelne":
        kwoty |= {"k_42": wartosc, "k_43": podatek}
    elif prawo_do_odliczenia == "czesciowe":
        # K_42 idzie w pełnej wysokości netto, K_43 to VAT razy proporcja (jak `_kolumny_kwot` w rejestrze zakupu).
        assert proporcja is not None
        kwoty |= {"k_42": wartosc, "k_43": _zaokr(podatek * proporcja)}
    return DokumentPrzemieszczenia(
        rodzaj=rodzaj,
        podstawa="art. 11 ust. 1",
        data=data,
        kraj=kod_kraju,
        nr_vat_ue=nr,
        wartosc=wartosc,
        stawka=stawka,
        prawo_do_odliczenia=prawo_do_odliczenia,
        data_powrotu=None,
        podatek=podatek,
        kwoty=kwoty,
        proporcja=proporcja,
    )


def zapisz(
    conn: sqlite3.Connection,
    dokument: DokumentPrzemieszczenia,
    *,
    call_off_id: int | None = None,
    wylaczenie_id: int | None = None,
) -> tuple[int, str]:
    """Zapisuje przemieszczenie i nadaje mu numer WEW w roku przemieszczenia. Zwraca (id, numer).
    `wylaczenie_id` wskazuje wyłączenie, z którego powstało WDT dnia ustania. Wywołujący trzyma transakcję."""
    dowod = nastepny_dowod_wew(conn, dokument.data.year)
    cur = conn.execute(
        """
        INSERT INTO rejestr_vat_przemieszczenie (
            okres, dowod_sprzedazy, data_przemieszczenia, rodzaj, podstawa, kraj, nr_vat_ue,
            wartosc, stawka, prawo_do_odliczenia, proporcja_odliczenia, data_powrotu, powod_braku_vat,
            call_off_id, k_21, k_23, k_24, k_42, k_43, opis, ilosc, wylaczenie_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            dokument.okres,
            dowod,
            dokument.data.isoformat(),
            dokument.rodzaj,
            dokument.podstawa,
            dokument.kraj,
            dokument.nr_vat_ue,
            str(dokument.wartosc),
            dokument.stawka,
            dokument.prawo_do_odliczenia,
            None if dokument.proporcja is None else str(dokument.proporcja),
            None if dokument.data_powrotu is None else dokument.data_powrotu.isoformat(),
            dokument.powod_braku_vat,
            call_off_id,
            *(str(dokument.kwoty[k]) if k in dokument.kwoty else None for k in _KOLUMNY_KWOT),
            dokument.opis,
            dokument.ilosc,
            wylaczenie_id,
        ),
    )
    return wymagany_lastrowid(cur), dowod


_SQL_WDT_Z_USTANIA = "SELECT 1 FROM rejestr_vat_przemieszczenie WHERE wylaczenie_id = ? AND anulowany_powod IS NULL"


def _wylaczenie_do_zmiany(conn: sqlite3.Connection, numer: str) -> tuple[int, date, str, Decimal, str]:
    """Wyłączenie po numerze WEW, które jeszcze nie wróciło i nie zakończyło się ustaniem. Zwraca
    (id, data wyjazdu, kraj, wartość, podstawa). Każda inna sytuacja to odmowa z powodem."""
    wiersz = conn.execute(
        """
        SELECT id, data_przemieszczenia, kraj, wartosc, podstawa, data_powrotu, anulowany_powod
        FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ? AND rodzaj = 'wylaczenie'
        """,
        (numer,),
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Brak wyłączenia o numerze {numer}. Numer ma postać WEW/RRRR/NNNN, jak przy zapisie.")
    id_wiersza, wyjazd, kraj, wartosc, podstawa, powrot, anulowany = wiersz
    if anulowany is not None:
        raise _odmowa(f"Wyłączenie {numer} jest anulowane.")
    if powrot is not None:
        raise _odmowa(f"Wyłączenie {numer} ma już powrót z dnia {powrot}: towar wrócił, więc nie ma ustania.")
    if conn.execute(_SQL_WDT_Z_USTANIA, (id_wiersza,)).fetchone() is not None:
        raise _odmowa(f"Wyłączenie {numer} jest już zakończone WDT z ustania.")
    return id_wiersza, date.fromisoformat(wyjazd), kraj, Decimal(wartosc), podstawa


def _termin_pkt_8_odmowa(numer: str, wyjazd: date, data: date) -> None:
    """Pkt 8 obejmuje czasowe użycie najwyżej przez 24 miesiące. Data po terminie to nie zdarzenie wylączenia,
    a program nie zgaduje, więc odmawia i wskazuje dzień terminu jako dzień obowiązku."""
    termin = _dodaj_miesiace(wyjazd, 24)
    if data > termin:
        raise _odmowa(
            f"Wyłączenie {numer} z art. 13 ust. 4 pkt 8 trwa najwyżej 24 miesiące, do {termin.isoformat()}. "
            f"Data {data.isoformat()} jest po terminie: obowiązek powstał w tym terminie. Wpisz dzień {termin.isoformat()}."
        )


def _powrot_pkt_8_po_terminie(numer: str, wyjazd: date, powrot: date) -> None:
    """Pkt 8 trwa najwyżej 24 miesiące. Powrót po tym terminie nie jest powrotem z wyłączenia: wyłączenie
    już ustało (art. 13 ust. 5), a towar wraca jako WNT. Program nie podpowiada daty powrotu, bo żadna
    nie zamknęłaby wyłączenia."""
    termin = _dodaj_miesiace(wyjazd, 24)
    if powrot > termin:
        raise _odmowa(
            f"Wyłączenie {numer} z art. 13 ust. 4 pkt 8 trwa najwyżej 24 miesiące, do {termin.isoformat()}. "
            "Powrót po tym terminie nie jest powrotem z wyłączenia: zapisz ustanie wyłączenia "
            f"(`rejestr-vat wylaczenie ustanie`) z dniem {termin.isoformat()}, a powrót towaru to WNT "
            "(art. 11 ust. 1 ustawy o VAT)."
        )


def zamknij_wylaczenie_powrotem(conn: sqlite3.Connection, *, dowod: str, data_powrotu: date) -> None:
    """Zapisuje datę powrotu towaru z wyłączenia (art. 13 ust. 4 pkt 6-8). Wyłączenie wpisane bez daty
    powrotu dostaje ją później, tym poleceniem. Ta sama data co przy przygotowaniu: nie wcześniej niż wyjazd,
    nie w przyszłości i w 24 miesiące dla pkt 8."""
    numer = dowod.strip()
    id_wiersza, wyjazd, _kraj, _wartosc, podstawa = _wylaczenie_do_zmiany(conn, numer)
    if data_powrotu < wyjazd:
        raise _odmowa("Data powrotu nie może być wcześniejsza niż data wyjazdu.")
    if data_powrotu > _dzisiaj():
        raise _odmowa("Data powrotu nie może być w przyszłości: wpisz ten dzień, kiedy towar wrócił.")
    if podstawa == PUNKTY_WYLACZEN["8"]:
        _powrot_pkt_8_po_terminie(numer, wyjazd, data_powrotu)
    conn.execute(
        "UPDATE rejestr_vat_przemieszczenie SET data_powrotu = ? WHERE id = ?",
        (data_powrotu.isoformat(), id_wiersza),
    )


def ustanie_wylaczenia(conn: sqlite3.Connection, *, dowod: str, data: date, nr_vat_ue: str) -> tuple[int, str]:
    """Ustanie warunków wyłączenia z art. 13 ust. 4 (art. 13 ust. 5): towar nie wrócił do Polski, bo został
    zbyty, zniszczony albo dalej wysłany. Powstaje WDT z art. 13 ust. 3 z obowiązkiem w dniu ustania (art. 20 ust. 4),
    o kwocie wyłączenia i z numerem VAT UE podatnika w kraju wyłączenia. Zwraca (id WDT, numer WEW)."""
    numer = dowod.strip()
    id_wiersza, wyjazd, kraj, wartosc, podstawa = _wylaczenie_do_zmiany(conn, numer)
    if data < wyjazd:
        raise _odmowa("Data ustania nie może być wcześniejsza niż data wyjazdu.")
    if data > _dzisiaj():
        raise _odmowa("Data ustania nie może być w przyszłości: ustanie to zdarzenie, które już nastąpiło.")
    if podstawa == PUNKTY_WYLACZEN["8"]:
        _termin_pkt_8_odmowa(numer, wyjazd, data)
    dokument = przygotuj(
        rodzaj="wdt",
        data=data,
        kraj=kraj,
        wartosc=wartosc,
        nr_vat_ue=nr_vat_ue,
    )
    dokument = replace(dokument, podstawa="art. 13 ust. 5", ustanie=True)
    return zapisz(conn, dokument, wylaczenie_id=id_wiersza)


@dataclass(frozen=True)
class OtwarteWylaczenie:
    """Wyłączenie, które nie wróciło i nie ustało: do ręcznego pilnowania przy kontroli i przy powrocie."""

    numer: str
    data: date
    kraj: str
    wartosc: Decimal
    punkt: str
    opis: str | None
    ilosc: str | None
    termin_pkt_8: date | None


def otwarte_wylaczenia(conn: sqlite3.Connection) -> tuple[OtwarteWylaczenie, ...]:
    """Wyłączenia bez daty powrotu, bez anulowania i bez WDT z ustania, po dacie wyjazdu."""
    wiersze = conn.execute(
        """
        SELECT w.dowod_sprzedazy, w.data_przemieszczenia, w.kraj, w.wartosc, w.podstawa, w.opis, w.ilosc
        FROM rejestr_vat_przemieszczenie w
        WHERE w.rodzaj = 'wylaczenie' AND w.anulowany_powod IS NULL AND w.data_powrotu IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM rejestr_vat_przemieszczenie u
              WHERE u.wylaczenie_id = w.id AND u.anulowany_powod IS NULL
          )
        ORDER BY w.data_przemieszczenia, w.dowod_sprzedazy
        """
    ).fetchall()
    wynik: list[OtwarteWylaczenie] = []
    for numer, data, kraj, wartosc, podstawa, opis, ilosc in wiersze:
        punkt = next(p for p, opisany in PUNKTY_WYLACZEN.items() if opisany == podstawa)
        wyjazd = date.fromisoformat(data)
        termin = _dodaj_miesiace(wyjazd, 24) if punkt == "8" else None
        wynik.append(
            OtwarteWylaczenie(
                numer=numer,
                data=wyjazd,
                kraj=kraj,
                wartosc=Decimal(wartosc),
                punkt=punkt,
                opis=opis,
                ilosc=ilosc,
                termin_pkt_8=termin,
            )
        )
    return tuple(wynik)


@dataclass(frozen=True)
class CallOff:
    """Zwalidowana wysyłka do magazynu call-off wysłana z Polski."""

    nazwa_nabywcy: str
    nr_vat_nabywcy: str
    kraj: str
    nr_vat_wlasny: str | None
    data_wysylki: date
    data_wprowadzenia: date
    termin: date
    wartosc: Decimal
    #: Ewidencja z art. 109 ust. 11c: adres magazynu, opis i ilość towaru. Wysyłki sprzed migracji 0368 mają NULL.
    adres_magazynu: str | None = None
    opis: str | None = None
    ilosc: str | None = None


def przygotuj_call_off(
    *,
    nazwa_nabywcy: str,
    nr_vat_nabywcy: str,
    nr_vat_wlasny: str | None = None,
    data_wysylki: date,
    data_wprowadzenia: date,
    wartosc: Decimal,
    adres_magazynu: str | None = None,
    opis: str | None = None,
    ilosc: str | None = None,
) -> CallOff:
    """Wysyłka do magazynu call-off (art. 13h ust. 2). Nabywca musi być znany z nazwy i numeru
    VAT UE w momencie wysyłki. Numer własny podatnika w kraju magazynu nie jest potrzebny przy wysyłce
    (art. 13h ust. 2 go nie wymaga); WDT z art. 13 ust. 3 po terminie albo ustaniu go wymaga."""
    nazwa = (nazwa_nabywcy or "").strip()
    if not nazwa:
        raise _odmowa("Podaj nazwę nabywcy: to on przejmuje towar z magazynu (art. 13h ust. 2 pkt 3).")
    if not (nr_vat_nabywcy or "").strip():
        raise _odmowa("Podaj numer VAT UE nabywcy (art. 13h ust. 2 pkt 3).")
    kod_kraju = _kraj_ue(_kraj_z_prefiksu(nr_vat_nabywcy))
    nr_nabywcy = _nr_vat_kraju(kod_kraju, nr_vat_nabywcy, "Numer VAT UE nabywcy")
    nr_wlasny = (
        _nr_vat_kraju(kod_kraju, nr_vat_wlasny, "Numer VAT UE podatnika w tym kraju")
        if (nr_vat_wlasny or "").strip()
        else None
    )
    if data_wysylki > data_wprowadzenia:
        raise _odmowa("Data wprowadzenia do magazynu nie może być wcześniejsza niż wysyłka.")
    if wartosc <= 0:
        raise _odmowa("Wartość (cena nabycia albo koszt wytworzenia) musi być większa od zera.")
    adres = (adres_magazynu or "").strip()
    opis_tekst = (opis or "").strip()
    ilosc_tekst = (ilosc or "").strip()
    if not adres or not opis_tekst or not ilosc_tekst:
        raise _odmowa(
            "Wysyłka do magazynu call-off wymaga adresu magazynu, opisu i ilości towaru: ewidencja z art. 109 ust. 11c "
            "ustawy o VAT odsyła do art. 54a ust. 1 rozporządzenia 282/2011. Podaj wszystkie trzy."
        )
    return CallOff(
        nazwa_nabywcy=nazwa,
        nr_vat_nabywcy=nr_nabywcy,
        kraj=kod_kraju,
        nr_vat_wlasny=nr_wlasny,
        data_wysylki=data_wysylki,
        data_wprowadzenia=data_wprowadzenia,
        termin=termin_przejecia(data_wprowadzenia),
        wartosc=_zaokr(wartosc),
        adres_magazynu=adres,
        opis=opis_tekst,
        ilosc=ilosc_tekst,
    )


def zapisz_call_off(conn: sqlite3.Connection, wysylka: CallOff) -> int:
    cur = conn.execute(
        """
        INSERT INTO rejestr_vat_call_off (
            nazwa_nabywcy, nr_vat_nabywcy, kraj, nr_vat_wlasny, data_wysylki,
            data_wprowadzenia, termin_przejecia, wartosc, adres_magazynu, opis, ilosc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            wysylka.nazwa_nabywcy,
            wysylka.nr_vat_nabywcy,
            wysylka.kraj,
            wysylka.nr_vat_wlasny,
            wysylka.data_wysylki.isoformat(),
            wysylka.data_wprowadzenia.isoformat(),
            wysylka.termin.isoformat(),
            str(wysylka.wartosc),
            wysylka.adres_magazynu,
            wysylka.opis,
            wysylka.ilosc,
        ),
    )
    return wymagany_lastrowid(cur)


@dataclass(frozen=True)
class ZdarzenieCallOff:
    """Przejęcie albo powrót z wysyłki call-off. `id` to numer zdarzenia, po którym idzie anulowanie."""

    id: int
    call_off_id: int
    rodzaj: str
    data: date
    wartosc: Decimal


@dataclass(frozen=True)
class WierszCallOff:
    id: int
    nazwa_nabywcy: str
    nr_vat_nabywcy: str
    kraj: str
    nr_vat_wlasny: str | None
    data_wysylki: date
    data_wprowadzenia: date
    termin: date
    wartosc: Decimal
    #: Suma przejęć (art. 13i) z tabeli zdarzeń.
    przejete: Decimal
    #: Suma powrotów towaru do Polski (art. 13l ust. 2) z tabeli zdarzeń.
    zwrocone: Decimal
    #: Suma WDT z art. 13 ust. 3 wpisanych z tej wysyłki: ustanie (art. 13k) i rozliczenie (art. 13l).
    wdt: Decimal
    #: Wysyłka anulowana z powodem: nie wchodzi do listy, skrzynki, zaległości ani VAT-UE.
    anulowana: bool
    #: Żywe przejęcia i powroty tej wysyłki, z numerami zdarzeń.
    zdarzenia: tuple[ZdarzenieCallOff, ...] = ()

    @property
    def konwersja(self) -> date:
        return konwersja_call_off(self.termin)

    @property
    def pozostalo(self) -> Decimal:
        return self.wartosc - self.przejete - self.zwrocone - self.wdt

    @property
    def zamknieta(self) -> bool:
        """Wysyłka nie wymaga już WDT z art. 13 ust. 3: cała wartość przejęta, wróciła albo ma WDT."""
        return self.pozostalo <= 0


_SQL_WIERSZ = """
SELECT c.id, c.nazwa_nabywcy, c.nr_vat_nabywcy, c.kraj, c.nr_vat_wlasny, c.data_wysylki,
       c.data_wprowadzenia, c.termin_przejecia, c.wartosc, c.anulowany_powod
FROM rejestr_vat_call_off c
"""


def _wszystkie_zdarzenia(conn: sqlite3.Connection) -> tuple[ZdarzenieCallOff, ...]:
    """Przejęcia i powroty bez anulowania, ze wszystkich wysyłek (także zamkniętych), w kolejności zapisu."""
    return tuple(
        ZdarzenieCallOff(
            id=int(zdarzenie_id),
            call_off_id=int(call_off_id),
            rodzaj=rodzaj,
            data=date.fromisoformat(data),
            wartosc=Decimal(wartosc),
        )
        for zdarzenie_id, call_off_id, rodzaj, data, wartosc in conn.execute(
            "SELECT id, call_off_id, rodzaj, data, wartosc FROM rejestr_vat_call_off_zdarzenie "
            "WHERE anulowany_powod IS NULL ORDER BY id"
        ).fetchall()
    )


def zdarzenia_call_off(conn: sqlite3.Connection) -> tuple[ZdarzenieCallOff, ...]:
    """Przejęcia i powroty z numerami do anulowania, także z wysyłek zamkniętych. Lista dla CLI, okna i strony."""
    return _wszystkie_zdarzenia(conn)


def _zdarzenia(conn: sqlite3.Connection) -> dict[int, list[ZdarzenieCallOff]]:
    """Zdarzenia wysyłek pogrupowane po numerze wysyłki, w kolejności zapisu."""
    wynik: dict[int, list[ZdarzenieCallOff]] = {}
    for zdarzenie in _wszystkie_zdarzenia(conn):
        wynik.setdefault(zdarzenie.call_off_id, []).append(zdarzenie)
    return wynik


def _wdt_z_wysylek(conn: sqlite3.Connection) -> dict[int, Decimal]:
    """Suma WDT z art. 13 ust. 3 wpisanych z każdej wysyłki (ustanie i rozliczenie). Częściowe ustanie
    zostawia resztę wysyłki otwartą, więc WDT jest sumą, a nie znacznikiem zamknięcia."""
    wynik: dict[int, Decimal] = {}
    for call_off_id, wartosc in conn.execute(
        "SELECT call_off_id, wartosc FROM rejestr_vat_przemieszczenie WHERE call_off_id IS NOT NULL AND anulowany_powod IS NULL"
    ).fetchall():
        klucz = int(call_off_id)
        wynik[klucz] = wynik.get(klucz, Decimal("0")) + Decimal(wartosc)
    return wynik


def _wiersz_call_off(wiersz: tuple, zdarzenia: list[ZdarzenieCallOff], wdt: Decimal) -> WierszCallOff:
    przejete = sum((z.wartosc for z in zdarzenia if z.rodzaj == "przejecie"), Decimal("0"))
    zwrocone = sum((z.wartosc for z in zdarzenia if z.rodzaj == "powrot"), Decimal("0"))
    return WierszCallOff(
        id=int(wiersz[0]),
        nazwa_nabywcy=wiersz[1],
        nr_vat_nabywcy=wiersz[2],
        kraj=wiersz[3],
        nr_vat_wlasny=wiersz[4],
        data_wysylki=date.fromisoformat(wiersz[5]),
        data_wprowadzenia=date.fromisoformat(wiersz[6]),
        termin=date.fromisoformat(wiersz[7]),
        wartosc=Decimal(wiersz[8]),
        przejete=przejete,
        zwrocone=zwrocone,
        wdt=wdt,
        anulowana=wiersz[9] is not None,
        zdarzenia=tuple(zdarzenia),
    )


def wiersz_call_off(conn: sqlite3.Connection, call_off_id: int) -> WierszCallOff:
    wiersz = conn.execute(_SQL_WIERSZ + " WHERE c.id = ?", (call_off_id,)).fetchone()
    if wiersz is None:
        raise _odmowa(f"Brak wysyłki call-off o numerze {call_off_id}.")
    return _wiersz_call_off(
        wiersz, _zdarzenia(conn).get(call_off_id, []), _wdt_z_wysylek(conn).get(call_off_id, Decimal("0"))
    )


def wiersze_call_off(conn: sqlite3.Connection) -> tuple[WierszCallOff, ...]:
    zdarzenia = _zdarzenia(conn)
    wdt = _wdt_z_wysylek(conn)
    return tuple(
        _wiersz_call_off(w, zdarzenia.get(int(w[0]), []), wdt.get(int(w[0]), Decimal("0")))
        for w in conn.execute(_SQL_WIERSZ + " WHERE c.anulowany_powod IS NULL ORDER BY c.id").fetchall()
    )


def _otwarta(wysylka: WierszCallOff) -> None:
    if wysylka.anulowana:
        raise _odmowa(f"Wysyłka {wysylka.id} jest anulowana.")
    if wysylka.zamknieta:
        raise _odmowa(
            f"Wysyłka {wysylka.id} jest już zamknięta: cała wartość została przejęta, wróciła albo ma WDT."
        )


def przejecie(conn: sqlite3.Connection, *, call_off_id: int, data: date, wartosc: Decimal | None = None) -> int:
    """Nabywca przejął towar z magazynu (art. 13i), całość albo część wartości. Przejęcie wpisuje się w
    terminie 12 miesięcy od wprowadzenia. WDT z art. 13 ust. 1 wykazuje faktura sprzedaży; program zmniejsza
    tylko pozostałą wartość wysyłki. Przejęcie po terminie odmawia, bo WDT z art. 13 ust. 3 już powstało."""
    wysylka = wiersz_call_off(conn, call_off_id)
    _otwarta(wysylka)
    if data < wysylka.data_wprowadzenia:
        raise _odmowa("Przejęcie nie może być wcześniej niż wprowadzenie towaru do magazynu.")
    if data > _dzisiaj():
        raise _odmowa("Przejęcie nie może być w przyszłości: przejęcie to zdarzenie, które już nastąpiło.")
    if data > wysylka.termin:
        raise _odmowa(
            f"Termin przejęcia minął {wysylka.termin.isoformat()}. Od {wysylka.konwersja.isoformat()} "
            "towar jest WDT z art. 13 ust. 3 (art. 13l): rozlicz wysyłkę zamiast przejęcia."
        )
    kwota = wysylka.pozostalo if wartosc is None else _zaokr(wartosc)
    if kwota <= 0:
        raise _odmowa("Wartość przejęcia musi być większa od zera.")
    if kwota > wysylka.pozostalo:
        raise _odmowa(
            f"Przejęcie {kwota} przekracza wartość pozostałą do przejęcia ({wysylka.pozostalo}) w wysyłce {call_off_id}."
        )
    cur = conn.execute(
        "INSERT INTO rejestr_vat_call_off_zdarzenie (call_off_id, rodzaj, data, wartosc) VALUES (?, 'przejecie', ?, ?)",
        (call_off_id, data.isoformat(), str(kwota)),
    )
    return wymagany_lastrowid(cur)


def _kwota_zdarzenia(wysylka: WierszCallOff, wartosc: Decimal | None, zdarzenie: str) -> Decimal:
    """Część wartości wysyłki, której dotyczy zdarzenie. Brak wartości to cała pozostała wartość."""
    if wartosc is None:
        return wysylka.pozostalo
    kwota = _zaokr(wartosc)
    if kwota <= 0:
        raise _odmowa(f"Część towaru przy zdarzeniu „{zdarzenie}” musi mieć wartość większą od zera.")
    if kwota > wysylka.pozostalo:
        raise _odmowa(
            f"Część towaru przy zdarzeniu „{zdarzenie}” ({kwota} zł) przekracza wartość pozostałą "
            f"w wysyłce {wysylka.id} ({wysylka.pozostalo} zł)."
        )
    return kwota


def powrot(conn: sqlite3.Connection, *, call_off_id: int, data: date, wartosc: Decimal | None = None) -> int:
    """Towar (całość albo część wartości) wrócił do Polski i jest zarejestrowany w ewidencji (art. 13l ust. 2):
    zmniejsza pozostałą wartość bez WDT. Reszta wysyłki zostaje otwarta. Powrót musi być w terminie 12 miesięcy."""
    wysylka = wiersz_call_off(conn, call_off_id)
    _otwarta(wysylka)
    if data < wysylka.data_wprowadzenia or data > wysylka.termin:
        raise _odmowa(
            f"Powrót towaru musi być w terminie od {wysylka.data_wprowadzenia.isoformat()} do "
            f"{wysylka.termin.isoformat()}."
        )
    if data > _dzisiaj():
        raise _odmowa("Powrót towaru nie może być w przyszłości: powrót to zdarzenie, które już nastąpiło.")
    kwota = _kwota_zdarzenia(wysylka, wartosc, "powrot")
    cur = conn.execute(
        "INSERT INTO rejestr_vat_call_off_zdarzenie (call_off_id, rodzaj, data, wartosc) VALUES (?, 'powrot', ?, ?)",
        (call_off_id, data.isoformat(), str(kwota)),
    )
    return wymagany_lastrowid(cur)


def _nr_wlasny_do_wdt(wysylka: WierszCallOff, nr_vat_wlasny: str | None) -> str:
    """Numer VAT UE podatnika w kraju magazynu do WDT z art. 13 ust. 3. Wysyłka może go nie mieć (przy
    wysyłce nie był wymagany), więc WDT wymaga go od wywołującego. Podany numer musi być zgodny z wysyłką."""
    podany = (nr_vat_wlasny or "").strip()
    if wysylka.nr_vat_wlasny is None:
        if not podany:
            raise _odmowa(
                f"Wysyłka {wysylka.id} nie ma numeru VAT UE podatnika w kraju magazynu, a WDT z art. 13 ust. 3 "
                "go wymaga. Podaj go (`--nr-vat-wlasny`)."
            )
        return _nr_vat_kraju(wysylka.kraj, podany, "Numer VAT UE podatnika w tym kraju")
    if podany and _nr_vat_kraju(wysylka.kraj, podany, "Numer VAT UE podatnika w tym kraju") != wysylka.nr_vat_wlasny:
        raise _odmowa(
            f"Numer {podany} nie jest numerem wysyłki {wysylka.id} ({wysylka.nr_vat_wlasny}). "
            "Podaj numer zapisany przy wysyłce albo pomiń go."
        )
    return wysylka.nr_vat_wlasny


def ustanie_warunkow(
    conn: sqlite3.Connection,
    *,
    call_off_id: int,
    data: date,
    powod: str,
    wartosc: Decimal | None = None,
    nr_vat_wlasny: str | None = None,
) -> tuple[int, str]:
    """Warunki call-off przestały być spełnione przed terminem dla części towaru (art. 13k): WDT z art. 13 ust. 3
    powstaje dnia zdarzenia, za tę część. Reszta wysyłki zostaje otwarta. Zwraca (id przemieszczenia, numer WEW)."""
    if powod not in POWODY_USTANIA:
        raise _odmowa(f"Powód {powod!r} nie jest znany. Dopuszczone: {', '.join(POWODY_USTANIA)}.")
    wysylka = wiersz_call_off(conn, call_off_id)
    _otwarta(wysylka)
    if data < wysylka.data_wprowadzenia or data > wysylka.termin:
        raise _odmowa(
            f"Zdarzenie z art. 13k musi być w terminie od {wysylka.data_wprowadzenia.isoformat()} do "
            f"{wysylka.termin.isoformat()}. Po terminie WDT wykazuje się konwersją (art. 13l)."
        )
    if data > _dzisiaj():
        raise _odmowa("Ustanie warunków call-off nie może być w przyszłości: to zdarzenie, które już nastąpiło.")
    nr = _nr_wlasny_do_wdt(wysylka, nr_vat_wlasny)
    kwota = _kwota_zdarzenia(wysylka, wartosc, "ustanie")
    dokument = DokumentPrzemieszczenia(
        rodzaj="wdt",
        podstawa=f"art. 13 ust. 3 (art. 13k ust. 1, {POWODY_USTANIA[powod]})",
        data=data,
        kraj=wysylka.kraj,
        nr_vat_ue=nr,
        wartosc=kwota,
        stawka=None,
        prawo_do_odliczenia=None,
        data_powrotu=None,
        kwoty={"k_21": kwota},
    )
    return zapisz(conn, dokument, call_off_id=call_off_id)


def rozlicz(
    conn: sqlite3.Connection, *, call_off_id: int, na_dzien: date, nr_vat_wlasny: str | None = None
) -> tuple[int, str]:
    """Po upływie terminu bez przejęcia, powrotu i ustania warunków: zapisuje WDT z art. 13 ust. 3 dnia
    następnego po terminie (art. 13l ust. 1) jako przemieszczenie WEW z numerem VAT UE podatnika w tym
    państwie. Zwraca (id przemieszczenia, numer WEW)."""
    wysylka = wiersz_call_off(conn, call_off_id)
    _otwarta(wysylka)
    if na_dzien <= wysylka.termin:
        raise _odmowa(
            f"Termin przejęcia trwa do {wysylka.termin.isoformat()}. WDT z art. 13 ust. 3 powstaje dnia "
            f"{wysylka.konwersja.isoformat()}, jeśli nabywca nie przejmie towaru do tego dnia. "
            "Rozlicz wysyłkę po terminie albo wpisz przejęcie."
        )
    if na_dzien > _dzisiaj():
        raise _odmowa(
            f"Dzień rozliczenia {na_dzien.isoformat()} jest w przyszłości. WDT z art. 13 ust. 3 wpisuje się "
            "po nastąpieniu zdarzenia, nie z wyprzedzeniem: rozlicz wysyłkę w dniu, w którym termin już minął."
        )
    nr = _nr_wlasny_do_wdt(wysylka, nr_vat_wlasny)
    dokument = DokumentPrzemieszczenia(
        rodzaj="wdt",
        podstawa="art. 13 ust. 3 (art. 13l ust. 1)",
        data=wysylka.konwersja,
        kraj=wysylka.kraj,
        nr_vat_ue=nr,
        wartosc=wysylka.pozostalo,
        stawka=None,
        prawo_do_odliczenia=None,
        data_powrotu=None,
        kwoty={"k_21": wysylka.pozostalo},
    )
    return zapisz(conn, dokument, call_off_id=call_off_id)


def zaleglosci(conn: sqlite3.Connection, okres: str) -> tuple[WierszCallOff, ...]:
    """Otwarte wysyłki, których WDT z art. 13 ust. 3 (konwersja) przypada w okresie `okres` albo wcześniej.
    JPK i VAT-UE za ten okres odmawiają, dopóki ich nie ma. Konwersja bez faktury ma obowiązek 15. dnia
    następnego miesiąca."""
    return tuple(
        w
        for w in wiersze_call_off(conn)
        if not w.zamknieta and okres_miesieczny(obowiazek_bez_faktury(w.konwersja)) <= okres
    )


def sprawdz_zaleglosci(conn: sqlite3.Connection, okres: str) -> None:
    """Bramka JPK i VAT-UE za `okres`: otwarte wysyłki call-off. WDT z przemieszczenia bez dowodu wywozu nie blokuje
    okresu: wchodzi do `wdt_do_okresu` z ostrzeżeniem (art. 42 ust. 12 i 12a ustawy o VAT)."""
    _sprawdz_call_off(conn, okres)


def _sprawdz_call_off(conn: sqlite3.Connection, okres: str) -> None:
    zalegle = zaleglosci(conn, okres)
    if not zalegle:
        return
    opis = "; ".join(
        f"wysyłka {w.id} do {w.nr_vat_nabywcy}: WDT z art. 13 ust. 3 dnia {w.konwersja.isoformat()}"
        for w in zalegle
    )
    raise NieprawidloweDaneError(
        f"Za {okres} nie można złożyć JPK ani VAT-UE: {opis}. Zamknij wysyłkę: `rejestr-vat call-off powrot`, "
        "`rejestr-vat call-off ustanie` albo `rejestr-vat call-off rozlicz --id N` (po terminie).",
        kod="rejestr_vat.call_off_zaleglosc",
    )


def zapisz_dowod_wywozu(conn: sqlite3.Connection, *, dowod: str, data_otrzymania: date, dokument: str) -> str:
    """Wpisuje dowód wywozu do WDT z przemieszczenia po numerze WEW (art. 42 ust. 1 pkt 2 i ust. 14 ustawy o VAT).
    Dowód przyjmuje się też po terminie deklaracji: wtedy poprawia się okres obowiązku (art. 42 ust. 12a).
    Wpis anulowany i inne rodzaje niż WDT nie mają dowodu wywozu. Zwraca numer WEW."""
    numer = dowod.strip()
    wiersz = conn.execute(
        "SELECT rodzaj, anulowany_powod, dowod_wywozu_data FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ?",
        (numer,),
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Nie ma przemieszczenia {numer}.")
    rodzaj, anulowany, wpisany = wiersz
    if anulowany is not None:
        raise _odmowa(f"Przemieszczenie {numer} jest anulowane, do anulowanego wpisu dowodu nie wpisuje się.")
    if rodzaj != "wdt":
        raise _odmowa(f"Dowód wywozu dotyczy WDT z art. 13 ust. 3, a {numer} to {rodzaj}. Ten rodzaj go nie wymaga.")
    if wpisany is not None:
        raise _odmowa(f"Dowód wywozu do {numer} jest już wpisany z dnia {wpisany}.")
    tekst = dokument.strip()
    if not tekst:
        raise _odmowa("Podaj dokument dowodu wywozu, np. numer CMR, MRN albo potwierdzenie.")
    conn.execute(
        "UPDATE rejestr_vat_przemieszczenie SET dowod_wywozu_data = ?, dowod_wywozu_dokument = ? WHERE dowod_sprzedazy = ?",
        (data_otrzymania.isoformat(), tekst, numer),
    )
    return numer


#: Kolumny K stawki krajowej dostawy z przemieszczenia: (podstawa, VAT), jak przy WDT z faktury.
_KOLUMNY_KRAJOWE_WDT: dict[str, tuple[str, str]] = {"23": ("k_19", "k_20"), "8": ("k_17", "k_18"), "5": ("k_15", "k_16")}
_SQL_WDT = (
    "SELECT dowod_sprzedazy, okres, data_przemieszczenia, kraj, nr_vat_ue, wartosc, stawka_krajowa, dowod_wywozu_data "
    "FROM rejestr_vat_przemieszczenie WHERE rodzaj = 'wdt' AND anulowany_powod IS NULL ORDER BY id"
)


@dataclass(frozen=True)
class WdtWOkresie:
    """WDT z przemieszczenia wykazana w okresie JPK albo VAT-UE: 0 % (`zerowa`, K_21) albo stawka krajowa."""

    dowod_sprzedazy: str
    data_przemieszczenia: str
    kraj: str
    nr_vat_ue: str
    wartosc: Decimal
    zerowa: bool
    kwoty: dict[str, Decimal]


def wdt_do_okresu(
    conn: sqlite3.Connection, okres: str, *, kwartalny: bool, dla_jpk: bool = True
) -> tuple[tuple[WdtWOkresie, ...], tuple[str, ...], tuple[str, ...]]:
    """WDT z przemieszczenia wykazane w `okres` (JPK albo VAT-UE), pozycje poza plikiem i uwagi informacyjne.
    Zwraca trzy wartości: wiersze, pozycje poza plikiem i uwagi. Pozycja poza plikiem to WDT bez dowodu w miesiącu
    obowiązku oraz (tylko dla VAT-UE, `dla_jpk=False`) WDT ze stawką krajową, której nie ma. Uwaga to dowód po terminie
    (korekta z art. 42 ust. 12a) albo WDT, która z tego okresu wypada. Żadna z nich nie odmawia.

    Reguła ta sama co dla WDT z faktury (`rejestr_vat.nabycie.wykazania`, art. 42 ust. 12 i 12a ustawy o VAT):
    dowód przed terminem deklaracji za miesiąc obowiązku daje 0 % w tym miesiącu; dowód po tym terminie wraca
    korektą do miesiąca obowiązku; bez dowodu WDT idzie ze stawką krajową w okresie następnym (kwartał następny,
    a przy miesięcznym kolejny po następnym miesiącu). Stawki krajowej program nie zna: podaje ją użytkownik.
    Okres, w którym dostawa ma wejść ze stawką krajową, bez stawki: dla JPK (`dla_jpk=True`) to odmowa okresu.
    Dla VAT-UE dostawy nie ma w informacji (art. 100 ust. 1 pkt 1 ustawy o VAT obejmuje WDT z art. 42 ust. 1, a VAT-UE
    nie niesie stawki krajowej), więc wypada z pozycji poza plikiem, bez odmowy.
    """
    wiersze: list[WdtWOkresie] = []
    poza_pliku: list[str] = []
    uwagi: list[str] = []
    for numer, okres_obowiazku, data, kraj, nr_vat, wartosc_tekst, stawka, dowod_data in conn.execute(_SQL_WDT).fetchall():
        wartosc = Decimal(wartosc_tekst)
        dowod = date.fromisoformat(dowod_data) if dowod_data is not None else None
        wykazanie = rv_nabycie.wykazania("WDT", okres_obowiazku, kwartalny=kwartalny, dowod=dowod)
        okres_bez_dowodu = rv_nabycie.wykazania("WDT", okres_obowiazku, kwartalny=kwartalny, dowod=None)[0].okres
        for wyk in wykazanie:
            if wyk.okres != okres:
                continue
            if wyk.zerowa:
                wiersze.append(WdtWOkresie(numer, data, kraj, nr_vat, wartosc, True, {"k_21": wartosc}))
                continue
            if stawka is None:
                if dla_jpk:
                    raise NieprawidloweDaneError(
                        f"Za {okres} nie można złożyć JPK: WDT {numer} z {okres_obowiazku} nie ma dowodu wywozu "
                        "do terminu deklaracji, więc wchodzi ze stawką krajową, a stawki krajowej nie ma. Podaj ją: "
                        f"`rejestr-vat przemieszczenie-stawka --numer {numer} --stawka 23|8|5`.",
                        kod="rejestr_vat.przemieszczenie_stawka_krajowa",
                    )
                poza_pliku.append(
                    f"WDT {numer} ({wartosc} zł) z {okres_obowiazku} wchodzi za {okres} ze stawką krajową, a stawki "
                    f"krajowej nie ma, więc nie wchodzi do informacji VAT-UE za {okres}. Podaj stawkę: "
                    f"`rejestr-vat przemieszczenie-stawka --numer {numer} --stawka 23|8|5`."
                )
                continue
            kolumna_podstawy, kolumna_podatku = _KOLUMNY_KRAJOWE_WDT[stawka]
            podatek = _zaokr(wartosc * Decimal(stawka) / Decimal("100"))
            wiersze.append(
                WdtWOkresie(numer, data, kraj, nr_vat, wartosc, False, {kolumna_podstawy: wartosc, kolumna_podatku: podatek})
            )
        poza, uwagi_dostawy = _uwagi_wdt(numer, okres, okres_obowiazku, okres_bez_dowodu, wartosc, dowod, wykazanie)
        poza_pliku.extend(poza)
        uwagi.extend(uwagi_dostawy)
    return tuple(wiersze), tuple(poza_pliku), tuple(uwagi)


def _uwagi_wdt(
    numer: str,
    okres: str,
    okres_obowiazku: str,
    okres_bez_dowodu: str,
    wartosc: Decimal,
    dowod: date | None,
    wykazanie: tuple[rv_nabycie.Wykazanie, ...],
) -> tuple[list[str], list[str]]:
    """Pozycje poza plikiem i uwagi dla WDT z przemieszczenia za `okres`, gdy dostawa nie wchodzi tak, jak wynika z wpisu.
    Brak dowodu w miesiącu obowiązku wypada z pozycji poza plikiem (art. 42 ust. 1 pkt 2 ustawy o VAT). Dowód po terminie
    i wypadnięcie z okresu stawki krajowej to uwagi informacyjne: dostawa jest w pliku albo wykazuje się ją gdzie indziej."""
    w_okresie = [w for w in wykazanie if w.okres == okres]
    poza_pliku: list[str] = []
    uwagi: list[str] = []
    if okres_obowiazku == okres and not w_okresie:
        poza_pliku.append(
            f"WDT {numer} ({wartosc} zł) z {okres} nie wchodzi do JPK ani VAT-UE za {okres}: brak dowodu wywozu "
            "(art. 42 ust. 1 pkt 2 ustawy o VAT). Wykaże się ją ze stawką krajową za "
            f"{okres_bez_dowodu}, jeżeli dowodu nie będzie przed terminem deklaracji za {okres_bez_dowodu}. "
            f"Wpisz dowód: `rejestr-vat przemieszczenie-dowod --numer {numer} --data-otrzymania RRRR-MM-DD "
            "--dokument TEKST`."
        )
    if okres_obowiazku == okres and any(w.korekta for w in w_okresie):
        uwagi.append(
            f"WDT {numer} ({wartosc} zł) z {okres}: dowód wywozu przyszedł po terminie deklaracji za {okres}, więc 0 % "
            "wykazuje się korektą tej deklaracji i informacji podsumowującej (art. 42 ust. 12a ustawy o VAT)."
        )
    # Kwartalnik: dowód po terminie ewidencji za miesiąc obowiązku, a przed terminem deklaracji kwartału. Plik za ten
    # miesiąc poszedł bez dowodu, więc 0 % wraca korektą ewidencji. Po terminie kwartału wykazanie ma `korekta`, nie tu.
    if (
        okres_obowiazku == okres
        and dowod is not None
        and dowod > rv_nabycie.termin_deklaracji(okres_obowiazku)
        and any(w.zerowa and not w.korekta for w in w_okresie)
    ):
        uwagi.append(
            f"WDT {numer} ({wartosc} zł) z {okres}: dowód wywozu przyszedł po terminie ewidencji za {okres}, a przed "
            f"terminem deklaracji kwartału, więc 0 % wykazuje się korektą JPK_V7K za {okres} i VAT-UE za {okres} "
            "(art. 42 ust. 12a ustawy o VAT)."
        )
    # Dowód przed terminem okresu stawki krajowej nic nie cofa: tam dostawy nie było, więc ostrzegamy dopiero po terminie.
    po_terminie_okresu = dowod is not None and dowod > rv_nabycie.termin_deklaracji(okres)
    if okres_bez_dowodu == okres and po_terminie_okresu and not w_okresie:
        uwagi.append(
            f"WDT {numer} ({wartosc} zł) z {okres_obowiazku} wypada z {okres}: dowód przyszedł po terminie deklaracji "
            f"za {okres}, a dostawę wykazuje się za miesiąc obowiązku (art. 42 ust. 12a ustawy o VAT). Jeżeli za "
            f"{okres} złożono deklarację ze stawką krajową, trzeba ją skorygować."
        )
    return poza_pliku, uwagi


@dataclass(frozen=True)
class KorektaEwidencjiWdt:
    """WDT kwartalnika, której dowód przyszedł po terminie ewidencji za miesiąc obowiązku, a przed terminem deklaracji
    kwartału. Plik za ten miesiąc poszedł bez dowodu, więc 0 % idzie korektą JPK_V7K za `okres` (art. 42 ust. 12a)."""

    dowod_sprzedazy: str
    okres: str
    wartosc: Decimal
    dowod: date
    #: Pierwszy i ostatni miesiąc kwartału, w którym leży `okres`: zakres złożeń JPK_V7K za ten kwartał.
    kwartal: tuple[str, str]


def _granice_kwartalu(okres: str) -> tuple[str, str]:
    """Pierwszy i ostatni miesiąc (`RRRR-MM`) kwartału, w którym leży `okres`."""
    poczatek = int(okres[5:7]) - (int(okres[5:7]) - 1) % 3
    return f"{okres[:4]}-{poczatek:02d}", f"{okres[:4]}-{poczatek + 2:02d}"


def korekty_ewidencji_wdt(conn: sqlite3.Connection) -> tuple[KorektaEwidencjiWdt, ...]:
    """WDT z przemieszczenia, które kwartalny podatnik koryguje w ewidencji JPK_V7K za miesiąc obowiązku: dowód po
    terminie tej ewidencji i nie później niż termin deklaracji kwartału. Dowód przed terminem ewidencji nic nie cofa,
    a po terminie deklaracji kwartału wraca korektą z `wykazania` (art. 42 ust. 12a ustawy o VAT). Skrzynka pokazuje te
    korekty, dopóki po dowodzie nie złożono JPK_V7K za kwartał."""
    wynik: list[KorektaEwidencjiWdt] = []
    for numer, okres, _data, _kraj, _nr_vat, wartosc_tekst, _stawka, dowod_data in conn.execute(_SQL_WDT).fetchall():
        if dowod_data is None or not rv_nabycie.okres_kwartalny(conn, okres):
            continue
        dowod = date.fromisoformat(dowod_data)
        kwartal = _granice_kwartalu(okres)
        if rv_nabycie.termin_deklaracji(okres) < dowod <= rv_nabycie.termin_deklaracji(kwartal[1]):
            wynik.append(
                KorektaEwidencjiWdt(
                    dowod_sprzedazy=numer,
                    okres=okres,
                    wartosc=Decimal(wartosc_tekst),
                    dowod=dowod,
                    kwartal=kwartal,
                )
            )
    return tuple(wynik)


def zapisz_stawke_krajowa(conn: sqlite3.Connection, *, dowod: str, stawka: str) -> str:
    """Wpisuje stawkę krajową WDT z przemieszczenia (art. 42 ust. 12 ustawy o VAT). Program jej nie zna, więc podaje ją
    użytkownik. Stawka jest potrzebna dopiero w okresie, w którym dostawa wchodzi ze stawką krajową: przed tym
    okresem można ją podać albo nie. Zwraca numer WEW."""
    numer = dowod.strip()
    wiersz = conn.execute(
        "SELECT rodzaj, anulowany_powod FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ?", (numer,)
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Nie ma przemieszczenia {numer}.")
    rodzaj, anulowany = wiersz
    if anulowany is not None:
        raise _odmowa(f"Przemieszczenie {numer} jest anulowane, stawki krajowej nie wpisuje się do anulowanego wpisu.")
    if rodzaj != "wdt":
        raise _odmowa(f"Stawka krajowa dotyczy WDT z art. 13 ust. 3, a {numer} to {rodzaj}.")
    if stawka not in STAWKI:
        raise _odmowa(f"Stawka krajowa to 23, 8 albo 5 %, dostałem {stawka!r}.")
    conn.execute("UPDATE rejestr_vat_przemieszczenie SET stawka_krajowa = ? WHERE dowod_sprzedazy = ?", (stawka, numer))
    return numer


def przeterminowane(conn: sqlite3.Connection, na_dzien: date) -> tuple[WierszCallOff, ...]:
    """Wysyłki po terminie, otwarte, bez rozliczenia: pozycja skrzynki pracy."""
    return tuple(w for w in wiersze_call_off(conn) if not w.zamknieta and na_dzien > w.termin)


def otwarte(conn: sqlite3.Connection) -> tuple[WierszCallOff, ...]:
    """Wysyłki, którym można jeszcze przypisać przejęcie, powrót albo ustanie (lista w oknie i na stronie)."""
    return tuple(w for w in wiersze_call_off(conn) if not w.zamknieta)


#: Kolumny wpisów anulowanych; zapis przed i po idzie do dziennika (kwoty K zostają w śladzie).
_KOLUMNY_PRZEMIESZCZENIA: tuple[str, ...] = (
    "id", "dowod_sprzedazy", "okres", "rodzaj", "kraj", "nr_vat_ue", "wartosc",
    "k_21", "k_23", "k_24", "k_42", "k_43", "call_off_id", "anulowany_powod",
)
_KOLUMNY_CALL_OFF: tuple[str, ...] = (
    "id", "nazwa_nabywcy", "nr_vat_nabywcy", "kraj", "nr_vat_wlasny", "data_wysylki",
    "data_wprowadzenia", "termin_przejecia", "wartosc", "anulowany_powod",
)
_KOLUMNY_ZDARZENIA: tuple[str, ...] = ("id", "call_off_id", "rodzaj", "data", "wartosc", "anulowany_powod")


def _anuluj_wiersz(
    conn: sqlite3.Connection,
    *,
    tabela: str,
    id_wiersza: int,
    kolumny: tuple[str, ...],
    powod: str,
    operacja_dziennika: str,
    nazwa: str,
) -> None:
    """Anulowanie zostawia wiersz z numerem i kwotami. JPK, VAT-UE, limit zwolnienia i zaległości go pomijają.
    Cofnięcia nie ma: poprawny wpis wystawia się od nowa. Ślad idzie do dziennika z danymi przed i po, w
    transakcji wołającego. `tabela` i `kolumny` to stałe tego modułu, nie dane od użytkownika."""
    powod_tekst = (powod or "").strip()
    if not powod_tekst:
        raise _odmowa(f"Anulowanie wymaga powodu: {nazwa}.")
    wiersz = conn.execute(f"SELECT {', '.join(kolumny)} FROM {tabela} WHERE id = ?", (id_wiersza,)).fetchone()
    if wiersz is None:
        raise _odmowa(f"Brak wpisu: {nazwa}.")
    dane_przed = dict(zip(kolumny, wiersz, strict=True))
    if dane_przed["anulowany_powod"] is not None:
        raise _odmowa(f"Ten wpis został już anulowany wcześniej: {nazwa}.")
    conn.execute(f"UPDATE {tabela} SET anulowany_powod = ? WHERE id = ?", (powod_tekst, id_wiersza))
    dziennik.zapisz(
        conn,
        operacja_dziennika,
        tabela,
        dane_przed=dane_przed,
        dane_po={"id": id_wiersza, "anulowany_powod": powod_tekst},
        encja_id=id_wiersza,
    )


def anuluj_przemieszczenie(conn: sqlite3.Connection, *, dowod: str, powod: str) -> str:
    """Anuluje przemieszczenie WDT, WNT albo wyłączenie po numerze WEW. Wysyłka call-off, z której powstało WDT z
    art. 13 ust. 3, wraca do otwartych. Zwraca numer anulowanego dokumentu."""
    numer = dowod.strip()
    wiersz = conn.execute(
        "SELECT id FROM rejestr_vat_przemieszczenie WHERE dowod_sprzedazy = ?", (numer,)
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Brak przemieszczenia o numerze {numer}. Numer ma postać WEW/RRRR/NNNN, jak przy zapisie.")
    if conn.execute(_SQL_WDT_Z_USTANIA, (int(wiersz[0]),)).fetchone() is not None:
        raise _odmowa(
            f"Przemieszczenie {numer} ma WDT z ustania wyłączenia. Najpierw anuluj ten WDT, potem wyłączenie."
        )
    _anuluj_wiersz(
        conn,
        tabela="rejestr_vat_przemieszczenie",
        id_wiersza=int(wiersz[0]),
        kolumny=_KOLUMNY_PRZEMIESZCZENIA,
        powod=powod,
        operacja_dziennika="rejestr_vat.przemieszczenie.anulowanie",
        nazwa=f"przemieszczenie {numer}",
    )
    return numer


def anuluj_call_off(conn: sqlite3.Connection, *, call_off_id: int, powod: str) -> None:
    """Anuluje wysyłkę call-off, która nie ma żywych przejęć, powrotów ani WDT. Najpierw trzeba anulować te wpisy,
    bo inaczej wartość już rozliczona zniknęłaby bez śladu w ich wpisach."""
    wiersz_call_off(conn, call_off_id)
    zywe = conn.execute(
        "SELECT (SELECT COUNT(*) FROM rejestr_vat_call_off_zdarzenie WHERE call_off_id = ? AND anulowany_powod IS NULL) "
        "+ (SELECT COUNT(*) FROM rejestr_vat_przemieszczenie WHERE call_off_id = ? AND anulowany_powod IS NULL)",
        (call_off_id, call_off_id),
    ).fetchone()[0]
    if zywe:
        raise _odmowa(
            f"Wysyłka {call_off_id} ma niezanulowane wpisy: {zywe} (przejęcia, powroty albo WDT). "
            "Najpierw je anuluj (`rejestr-vat call-off anuluj-zdarzenie`, `rejestr-vat przemieszczenie-anuluj`), "
            "potem wysyłkę."
        )
    _anuluj_wiersz(
        conn,
        tabela="rejestr_vat_call_off",
        id_wiersza=call_off_id,
        kolumny=_KOLUMNY_CALL_OFF,
        powod=powod,
        operacja_dziennika="rejestr_vat.call_off.anulowanie",
        nazwa=f"wysyłka call-off {call_off_id}",
    )


def anuluj_zdarzenie_call_off(conn: sqlite3.Connection, *, zdarzenie_id: int, powod: str) -> None:
    """Anuluje przejęcie albo powrót z wysyłki call-off: pozostała wartość wysyłki wraca o kwotę zdarzenia."""
    _anuluj_wiersz(
        conn,
        tabela="rejestr_vat_call_off_zdarzenie",
        id_wiersza=zdarzenie_id,
        kolumny=_KOLUMNY_ZDARZENIA,
        powod=powod,
        operacja_dziennika="rejestr_vat.call_off_zdarzenie.anulowanie",
        nazwa=f"zdarzenie wysyłki {zdarzenie_id}",
    )
