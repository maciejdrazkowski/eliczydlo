"""Parser wyciągów bankowych w formacie MT940.

Napisany samodzielnie, NIE korzysta z biblioteki `mt-940`
(`src/requirements.lock`, `pyproject.toml`) mimo że jest ona już w
zależnościach stosu. Powód: wymaganie nadrzędne tego parsera to
"nierozpoznana pozycja to wyjątek z numerem linii i cytatem tej linii,
nigdy pominięcie" — biblioteka `mt-940` jest zaprojektowana odwrotnie
(parsuje możliwie dużo, po cichu ignorując pola/warianty, których nie
rozpoznaje, co jest właściwym zachowaniem dla ogólnego narzędzia, ale
dokładnie tym, czego to zadanie zabrania). Zamiast owijać bibliotekę w
dodatkową warstwę kontrolną (i tak musielibyśmy sami śledzić numery
linii, bo `mt940.parse` ich nie eksponuje), prostszy i bardziej
przewidywalny jest własny, świadomie ograniczony parser.

Zakres: pojedynczy plik może zawierać jeden lub więcej wyciągów
(statement) rozdzielonych linią `-` (konwencja SWIFT). Rozpoznawane
pola: `:20:`, `:25:`, `:60F:`/`:60M:` (saldo otwarcia), `:61:`
(pozycja transakcji), `:86:` (opis pozycji — dowiązywany do
POPRZEDZAJĄCEJ `:61:`), `:62F:`/`:62M:` (saldo zamknięcia — zapisywane
do wiersza wyciągu w `bank_wyciag`, migracja 0059; zgodność z pozycjami
sprawdza parser, łańcuch sald: `bank.salda` nad bazą). Pola `:28C:`, `:64:`, `:65:`,
`:34F:`, `:NS:` są rozpoznawane jako istniejące, ale świadomie ignorowane (informacyjne,
nie wpływają na listę transakcji). `:NS:` (blok danych niestandardowych,
spotykany w eksportach części banków PL) NIE ma kształtu zwykłego tagu
SWIFT (dwie cyfry + do dwóch liter) — same litery, zero cyfr — więc
`_RE_TAG` ma dla niego jawny wyjątek w wyrażeniu regularnym (alternatywa
`NS`). Bez tego wyjątku `:NS:` nigdy by nie dopasował ogólnego wzorca
tagu i wpis w `_TAGI_IGNOROWANE` byłby MARTWY — linia `:NS:...` nie
trafiałaby nawet do rozpoznania tagu, tylko byłaby po cichu doklejana
jako kontynuacja treści POPRZEDNIEGO otwartego pola (np. `:86:`),
mieszając jej treść z opisem transakcji. Zdecydowano rozszerzyć regex
(zamiast usunąć wpis z `_TAGI_IGNOROWANE`), bo intencja poprzedniego
autora — udokumentowana tu i przy `_TAGI_IGNOROWANE` — była jawna:
`:NS:` miał być rozpoznawany i ignorowany jak `:28C:`/`:64:`/`:65:`/
`:34F:`, nie cicho wchłaniany gdzie indziej.

Odporność na warianty banków:
- **kodowanie** — próba dekodowania UTF-8, potem cp1250 (Windows-1250,
  typowe dla banków PL), potem ISO-8859-2. Gałąź "błąd, gdy żadne
  kodowanie nie pasuje" w `_dekoduj` jest w praktyce NIEOSIĄGALNA:
  ISO-8859-2 jest kodowaniem "totalnym" (każdy bajt 0x00-0xFF ma w nim
  jakieś odwzorowanie), więc ostatnia próba zawsze się powiedzie —
  zostawiona jako świadoma asekuracja (patrz komentarz przy `raise` w
  `_dekoduj`), nie jako coś, co realny plik może dziś wywołać. Bajty
  spoza żadnego z tych trzech kodowań i tak kończą parsowanie błędem —
  tyle że strukturalnym (`NieprawidloweDaneError` z kodem
  `bank.mt940_parsing`, o nierozpoznanej linii),
  bo zdekodowany gibberish nie dopasuje się do żadnego rozpoznawanego
  tagu (patrz `test_dekodowanie_niepoprawnych_bajtow_dochodzi_do_bledu_
  struktury_a_nie_cichej_utraty` w testach).
- **separatory linii** — `str.splitlines` obsługuje `\\r\\n`, `\\r`,
  `\\n` jednolicie.
- **układ pól `:61:`** — pola opcjonalne (data księgowania, kod waluty,
  typ transakcji, referencja dodatkowa po `//`) są faktycznie
  opcjonalne w wyrażeniu regularnym; wymagane jest wyłącznie to, co
  SWIFT wymaga zawsze: data waluty (6 cyfr), znak C/D/RC/RD, kwota
  (liczba z przecinkiem dziesiętnym).
- **układ pola `:86:`** — traktowany jako wolny tekst (opis), złączony
  z ewentualnych linii kontynuacji bez dodawania znaku (bank łamie pole co 65
  znaków, także w środku słowa), ze znormalizowanym białym znakiem;
  program nie próbuje dekomponować podpól strukturalnych (`~00~20...`),
  bo różne banki używają ich różnie i błędne założenie o strukturze
  byłoby gorsze niż brak dekompozycji.

Twardy wymóg (nie do obejścia): każda pozycja `:61:`, której nie da się
dopasować do wzorca, oraz każda linia spoza jakiegokolwiek rozpoznanego
kontekstu, kończy parsowanie wyjątkiem `NieprawidloweDaneError` z kodem
`bank.mt940_parsing`, numerem linii i cytatem jej treści. Zero `continue`
na nierozpoznanej pozycji.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bank.model import PozycjaWyciagu, WyciagBankowy
from eliczydlo.bank.reguly import _RE_RACHUNEK_W_OPISIE
from eliczydlo.bledy import NieprawidloweDaneError

_KODOWANIA_DO_PROBY: tuple[str, ...] = ("utf-8", "cp1250", "iso-8859-2")

#: Kształt zwykłego tagu SWIFT: dwie cyfry + do dwóch liter ("61", "28C",
#: "60F"). `NS` jest jawnym wyjątkiem od tego kształtu (patrz akapit o
#: `:NS:` w docstringu modułu) — bez alternatywy `|NS` linia `:NS:...`
#: nigdy by nie dopasowała tego wzorca i wpis `"NS"` w `_TAGI_IGNOROWANE`
#: byłby martwy.
_RE_TAG = re.compile(r"^:(?P<tag>[0-9]{2}[A-Z]{0,2}|NS):(?P<tresc>.*)$")
_RE_SALDO = re.compile(
    r"^(?P<znak>[CD])(?P<data>\d{6})(?P<waluta>[A-Z]{3})(?P<kwota>\d+,\d{0,2})$"
)
_RE_61 = re.compile(
    r"^(?P<data_waluty>\d{6})"
    r"(?P<data_ksiegowania>\d{4})?"
    r"(?P<znak>RC|RD|C|D)"
    r"(?P<kod_waluty>[A-Z])?"
    r"(?P<kwota>\d+,\d{0,2})"
    r"(?P<typ>[A-Z][A-Z0-9]{3})?"
    r"(?P<referencja>[^/\n]*)"
    r"(?://(?P<referencja_dodatkowa>.*))?$"
)

#: Tagi rozpoznawane jako istniejące, ale bez wpływu na listę pozycji.
_TAGI_IGNOROWANE = frozenset({"13", "28", "28C", "34F", "64", "65", "NS"})


def _dekoduj(zawartosc: bytes | str) -> str:
    if isinstance(zawartosc, str):
        return zawartosc
    bledy: list[str] = []
    for kodowanie in _KODOWANIA_DO_PROBY:
        try:
            return zawartosc.decode(kodowanie)
        except UnicodeDecodeError as exc:
            bledy.append(f"{kodowanie}: {exc}")
    # Świadoma asekuracja, NIE testowalne zachowanie: ISO-8859-2 (ostatnia
    # próba wyżej) akceptuje każdy bajt, więc ta linia nigdy dziś nie
    # wykonuje się dla żadnych realnych danych wejściowych (patrz akapit
    # "kodowanie" w docstringu modułu). Zostawiona na wypadek przyszłej
    # zmiany `_KODOWANIA_DO_PROBY`.
    raise NieprawidloweDaneError(  # pragma: no cover — patrz komentarz wyżej
        "Nie udało się zdekodować pliku MT940 żadnym ze znanych kodowań "
        f"({', '.join(_KODOWANIA_DO_PROBY)}):\n" + "\n".join(bledy), kod="bank.mt940_parsing"
    )


def _data_iso(rrmmdd: str) -> str:
    rr, mm, dd = rrmmdd[0:2], rrmmdd[2:4], rrmmdd[4:6]
    return f"{2000 + int(rr):04d}-{mm}-{dd}"


def _data_dnia(rrmmdd: str, nr_linii: int, tresc_linii: str) -> date:
    """Data waluty z pola :61: (RRMMDD). Dzień, którego nie ma w kalendarzu (30.02), to błąd pliku."""
    try:
        return date(2000 + int(rrmmdd[0:2]), int(rrmmdd[2:4]), int(rrmmdd[4:6]))
    except ValueError as exc:
        raise NieprawidloweDaneError(
            f"Nieistniejąca data {rrmmdd!r} w linii {nr_linii}: {tresc_linii!r}",
            kod="bank.mt940_parsing",
        ) from exc


def _data_ksiegowania(data_waluty: date, mmdd: str, nr_linii: int, tresc_linii: str) -> date:
    """Data księgowania z pola :61: to MMDD bez roku. Rok bierze się z daty waluty: spośród
    roku poprzedniego, bieżącego i następnego wybiera ten, przy którym data leży najbliżej
    waluty. Dzięki temu księgowanie 31.12 przy walucie 02.01 wypada w poprzednim roku."""
    kandydaci: list[date] = []
    for rok in (data_waluty.year - 1, data_waluty.year, data_waluty.year + 1):
        try:
            kandydaci.append(date(rok, int(mmdd[0:2]), int(mmdd[2:4])))
        except ValueError:
            continue
    if not kandydaci:
        raise NieprawidloweDaneError(
            f"Nieistniejąca data księgowania {mmdd!r} w linii {nr_linii}: {tresc_linii!r}",
            kod="bank.mt940_parsing",
        )
    return min(kandydaci, key=lambda dzien: abs(dzien - data_waluty))


def _kwota(tekst: str) -> Decimal:
    try:
        return Decimal(tekst.replace(",", "."))
    except InvalidOperation as exc:  # pragma: no cover — regex już wymusza cyfry+przecinek
        raise NieprawidloweDaneError(
            f"Nieprawidłowa kwota MT940: {tekst!r}", kod="bank.mt940_parsing"
        ) from exc


def _normalizuj_opis(tresc: str) -> str:
    return re.sub(r"\s+", " ", tresc).strip()


#: Polski numer rachunku (26 cyfr) z opcjonalnym PL, także ze spacjami.
_RE_RACHUNEK_PL = re.compile(r"(?<![0-9A-Z])(?:PL)?\s*(\d{2}(?:\s?\d{4}){6})(?!\d)")


#: Kształt obcego IBAN-u: kod kraju, dwie cyfry kontrolne i BBAN. Sufiks po ukośniku odcinamy wcześniej.
_RE_IBAN_OBCY = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}")


def _rachunek_z_pola_25(tresc: str) -> str | None:
    """Rachunek własny z pola `:25:`, w postaci, z jaką rachunek leży w kartotece. Polski numer wraca
    jako `PL` + 26 cyfr, obcy IBAN bez spacji i sufiksu. Banki dopisują ukośnik na początku, walutę po
    ukośniku albo drugą linię z nazwą. Zapis, którego nie da się rozpoznać, wraca jako None,
    a wołający go odrzuca z numerem linii."""
    pierwsza = (tresc.strip().splitlines() or [""])[0].strip()
    trafienie = _RE_RACHUNEK_PL.search(pierwsza.upper())
    if trafienie is not None:
        return "PL" + "".join(trafienie.group(1).split())
    kandydat = pierwsza.lstrip("/").split("/")[0].replace(" ", "").upper()
    if not kandydat.startswith("PL") and _RE_IBAN_OBCY.fullmatch(kandydat):
        return kandydat
    return None


def _rachunki_kontrahenta(opis: str, wlasny: str | None) -> set[str]:
    """Numery rachunku z opisu `:86:` w postaci `PL` + 26 cyfr (jak z `:25:`), bez rachunku własnego.
    Goły numer i numer przyklejony do podpola (`~38PL...`) rozpoznaje ten sam wzorzec co `reguly`."""
    znalezione = {"PL" + "".join(m.group(1).split()) for m in _RE_RACHUNEK_W_OPISIE.finditer(opis)}
    return znalezione - {wlasny}


class _ParserMT940:
    def __init__(self, tekst: str, zrodlo_pliku: str) -> None:
        self._linie = tekst.splitlines()
        self._zrodlo_pliku = zrodlo_pliku
        self._pozycje: list[PozycjaWyciagu] = []
        self._wyciagi: list[WyciagBankowy] = []
        self._rachunek: str | None = None
        self._saldo_otwarcia: Decimal | None = None
        self._numer: str | None = None
        self._data_otwarcia: str | None = None
        # Indeks pierwszej pozycji OTWARTEGO wyciągu na wspólnej liście
        # `self._pozycje` — wyciąg zamykany na :62F: bierze z tej listy
        # wycinek, więc pole :86:, które przyjdzie PO zamknięciu, nie
        # doklei się do pozycji poprzedniego wyciągu (wcześniej przydryło
        # się cicho do ostatniej pozycji całą pliku).
        self._start_wyciagu = 0
        self._saldo_biezace: Decimal | None = None
        self._waluta: str | None = None
        # Ustawiane po zamknięciu wyciągu (:62F:/:62M:, linia `-`), zerowane przez :25: i :60F:.
        self._po_zamknieciu = False

    def _blad(self, nr_linii: int, tresc_linii: str, kontekst: str) -> NieprawidloweDaneError:
        return NieprawidloweDaneError(
            f"Nierozpoznana pozycja MT940 w linii {nr_linii} ({kontekst}): {tresc_linii!r}", kod="bank.mt940_parsing"
        )

    def _resetuj_wyciag(self) -> None:
        self._rachunek = None
        self._saldo_otwarcia = None
        self._saldo_biezace = None
        self._numer = None
        self._data_otwarcia = None
        self._waluta = None
        self._start_wyciagu = len(self._pozycje)

    def _zamknij_wyciag(
        self, saldo_zamkniecia: Decimal | None, data_zamkniecia: str | None, nr_linii: int | None
    ) -> None:
        """Zamyka OTWARTY wyciąg (nagłówek :25: + :60F:) wierszem
        `WyciagBankowy`. Gdy plik podaje saldo zamknięcia (:62F:/:62M:),
        a suma pozycji z saldem otwarcia go nie daje, cały plik jest odrzucony
        przed zapisem: niezgodność pliku to błąd pliku, a nie rozjazd między
        wyciągami. Rozjazd łańcucha sald (`bank.salda`) dotyczy wyłącznie
        zgodności kolejnych wyciągów. Wyciąg bez :60F: nie powstaje wcale:
        saldo otwarcia jest nieznane, a zgadywać go nie wolno."""
        if (
            self._rachunek is not None
            and self._saldo_otwarcia is not None
            and self._saldo_biezace is not None
        ):
            if saldo_zamkniecia is not None and saldo_zamkniecia != self._saldo_biezace:
                roznica = saldo_zamkniecia - self._saldo_biezace
                raise NieprawidloweDaneError(
                    f"Saldo zamknięcia ({saldo_zamkniecia}) w linii {nr_linii} nie zgadza się "
                    f"z saldem otwarcia powiększonym o sumę pozycji ({self._saldo_biezace}), "
                    f"różnica {roznica}. Plik nie został zaimportowany — sprawdź wyciąg w banku.",
                    kod="bank.mt940_saldo",
                )
            self._wyciagi.append(
                WyciagBankowy(
                    rachunek_wlasny=self._rachunek,
                    numer=self._numer,
                    saldo_otwarcia=self._saldo_otwarcia,
                    saldo_zamkniecia=saldo_zamkniecia,
                    data_otwarcia=self._data_otwarcia,
                    data_zamkniecia=data_zamkniecia,
                    pozycje=tuple(self._pozycje[self._start_wyciagu :]),
                    zrodlo_pliku=self._zrodlo_pliku,
                    waluta=self._waluta,
                )
            )
        self._resetuj_wyciag()
        self._po_zamknieciu = True

    def _pole_saldo(
        self, tresc: str, nr_linii: int, tresc_linii: str, nazwa_pola: str
    ) -> tuple[Decimal, str | None, str]:
        m = _RE_SALDO.match(tresc.strip())
        if not m:
            raise self._blad(nr_linii, tresc_linii, f"saldo {nazwa_pola}")
        znak = 1 if m.group("znak") == "C" else -1
        return znak * _kwota(m.group("kwota")), _data_iso(m.group("data")), m.group("waluta")

    def _przetworz_pole(self, tag: str, tresc: str, nr_linii: int, tresc_linii: str) -> None:
        if tag == "20":
            # referencja wyciągu — do `bank_wyciag.numer` (migracja 0059)
            self._numer = tresc.strip() or None
            return
        if tag == "25":
            rachunek = _rachunek_z_pola_25(tresc)
            if rachunek is None:
                raise self._blad(nr_linii, tresc_linii, "rachunek własny :25:")
            self._rachunek = rachunek
            self._po_zamknieciu = False
            return
        if tag in ("60F", "60M"):
            saldo, data, waluta = self._pole_saldo(tresc, nr_linii, tresc_linii, ":60F:/:60M: (saldo otwarcia)")
            self._saldo_otwarcia = saldo
            self._saldo_biezace = saldo
            self._po_zamknieciu = False
            self._data_otwarcia = data
            self._waluta = waluta
            return
        if tag in ("62F", "62M"):
            saldo_zamkniecia, data_zamkniecia, waluta_zamkniecia = self._pole_saldo(
                tresc, nr_linii, tresc_linii, ":62F:/:62M: (saldo zamknięcia)"
            )
            if self._waluta is not None and waluta_zamkniecia != self._waluta:
                raise NieprawidloweDaneError(
                    f"Waluta salda zamknięcia ({waluta_zamkniecia}) w linii {nr_linii} różni się od waluty "
                    f"salda otwarcia ({self._waluta}). Plik nie został zaimportowany.",
                    kod="bank.mt940_saldo",
                )
            self._zamknij_wyciag(saldo_zamkniecia, data_zamkniecia, nr_linii)
            return
        if tag == "61":
            self._przetworz_61(tresc, nr_linii, tresc_linii)
            return
        if tag == "86":
            self._przetworz_86(tresc, nr_linii, tresc_linii)
            return
        if tag in _TAGI_IGNOROWANE:
            return
        raise NieprawidloweDaneError(
            f"Nieznany tag MT940 ':{tag}:' w linii {nr_linii}: {tresc_linii!r}. "
            "Rozszerz `_TAGI_IGNOROWANE` albo dodaj obsługę, jeśli to legalny wariant banku.",
            kod="bank.mt940_parsing",
        )

    def _przetworz_61(self, tresc: str, nr_linii: int, tresc_linii: str) -> None:
        # Druga linia pola :61: (podpole 9, [34x]) to opis dodatkowy, nie część wzorca pierwszej linii.
        pierwsza, _, dodatek = tresc.partition("\n")
        m = _RE_61.match(pierwsza.strip())
        if not m:
            raise self._blad(nr_linii, tresc_linii, "pozycja transakcji :61:")
        if self._rachunek is None or self._saldo_biezace is None:
            raise NieprawidloweDaneError(
                f"Pozycja :61: w linii {nr_linii} przed polem :25: (rachunek) albo "
                ":60F:/:60M: (saldo otwarcia) — plik nie zaczyna się nagłówkiem wyciągu.",
                kod="bank.mt940_parsing",
            )
        # SWIFT: RC (storno uznania) obciąża rachunek, RD (storno obciążenia) uznaje.
        znak = -1 if m.group("znak") in ("D", "RC") else 1
        kwota = znak * _kwota(m.group("kwota"))
        self._saldo_biezace = self._saldo_biezace + kwota

        data_waluty = _data_dnia(m.group("data_waluty"), nr_linii, tresc_linii)
        data_ksiegowania = None
        if m.group("data_ksiegowania"):
            # SWIFT nie przewiduje roku dla daty księgowania (MMDD), więc rok wynika z daty waluty.
            data_ksiegowania = _data_ksiegowania(
                data_waluty, m.group("data_ksiegowania"), nr_linii, tresc_linii
            ).isoformat()

        referencja = (m.group("referencja") or "").strip() or None
        self._pozycje.append(
            PozycjaWyciagu(
                rachunek_wlasny=self._rachunek,
                data_waluty=data_waluty.isoformat(),
                data_ksiegowania=data_ksiegowania,
                kwota=kwota,
                saldo_po=self._saldo_biezace,
                opis=_normalizuj_opis(dodatek),
                nr_referencyjny_banku=referencja,
                zrodlo_pliku=self._zrodlo_pliku,
                typ_zrodla="mt940",
            )
        )

    def _przetworz_86(self, tresc: str, nr_linii: int, tresc_linii: str) -> None:
        if self._po_zamknieciu:
            # :86: po :62F:/:62M:, :64: albo :65: opisuje cały wyciąg, a nie pozycję. Model nie ma na to pola.
            return
        # :86: dowiązuje się wyłącznie do pozycji OTWARTEGO wyciągu —
        # po :62F:/:62M: wyciąg jest zamknięty, a ostatnia pozycja listy
        # należałaby już do POPRZEDNIEGO wyciągu.
        if self._saldo_otwarcia is None or len(self._pozycje) <= self._start_wyciagu:
            raise NieprawidloweDaneError(
                f"Pole :86: w linii {nr_linii} bez poprzedzającej pozycji :61: — treść: {tresc_linii!r}",
                kod="bank.mt940_parsing",
            )
        ostatnia = self._pozycje[-1]
        # Opis z drugiej linii :61: (podpole 9) idzie przed treścią :86:; razem tworzą jeden opis pozycji.
        opis = " ".join(czesc for czesc in (ostatnia.opis, _normalizuj_opis(tresc)) if czesc)
        kandydaci = _rachunki_kontrahenta(opis, self._rachunek)
        # Jeden numer poza rachunkiem własnym to kontrahent. Kilka to brak rozstrzygnięcia: program żadnego nie wybiera.
        kontrahent = next(iter(kandydaci)) if len(kandydaci) == 1 else ostatnia.kontrahent_rachunek
        self._pozycje[-1] = replace(ostatnia, opis=opis, kontrahent_rachunek=kontrahent)

    def parsuj_wyciagi(self) -> list[WyciagBankowy]:
        """Parsuje linie na listę ZAMKNIĘTYCH wyciągów (`WyciagBankowy`)
        w kolejności występowania w pliku; płaską listą pozycji dzieli się
        `parsuj` (modułowa funkcja poniżej). Wyciąg zamyka :62F:/:62M:
        albo linia `-`; plik kończący się bez żadnego z nich zamknięcie
        dostaje na końcu, z saldem zamknięcia NIEZNANYM (None) — brak
        danych to brak asercji, nie zgadywanie."""
        biezacy_tag: str | None = None
        biezaca_tresc: list[str] = []
        biezacy_nr_linii = 0
        biezaca_linia_tekst = ""

        def zamknij_pole() -> None:
            if biezacy_tag is None:
                return
            # Bank łamie :86: co 65 znaków, także w środku słowa, więc jego linie sklejamy bez znaku.
            # Pozostałe pola to linie oddzielone znakiem nowej linii.
            tresc = "".join(biezaca_tresc) if biezacy_tag == "86" else "\n".join(biezaca_tresc)
            self._przetworz_pole(biezacy_tag, tresc, biezacy_nr_linii, biezaca_linia_tekst)

        for i, linia in enumerate(self._linie, start=1):
            oczyszczona = linia.strip()
            if oczyszczona == "":
                zamknij_pole()
                biezacy_tag = None
                biezaca_tresc = []
                continue
            if oczyszczona == "-":
                zamknij_pole()
                biezacy_tag = None
                biezaca_tresc = []
                self._zamknij_wyciag(None, None, None)
                continue

            m = _RE_TAG.match(linia)
            if m:
                zamknij_pole()
                biezacy_tag = m.group("tag")
                biezaca_tresc = [m.group("tresc")]
                biezacy_nr_linii = i
                biezaca_linia_tekst = linia
                continue

            if biezacy_tag is None:
                raise NieprawidloweDaneError(
                    f"Linia {i} spoza jakiegokolwiek pola MT940 (brak poprzedzającego ':NN:'): {linia!r}",
                    kod="bank.mt940_parsing",
                )
            biezaca_tresc.append(linia)

        zamknij_pole()
        self._zamknij_wyciag(None, None, None)
        return self._wyciagi


def parsuj_wyciagi(zawartosc: bytes | str, zrodlo_pliku: str) -> list[WyciagBankowy]:
    """Parsuje treść pliku MT940 (jeden lub więcej wyciągów rozdzielonych
    linią `-`) na listę `WyciagBankowy` — wyciągów z saldami otwarcia i
    zamknięcia oraz przynależnymi pozycjami, w kolejności występowania w
    pliku. Droga importu w `uslugi.bank`; `parsuj` niżej dzieli z nią
    parser i zwraca samą płaską listę pozycji.

    Rzuca `NieprawidloweDaneError` z kodem `bank.mt940_parsing` (a przy
    niezgodnym saldzie zamknięcia z kodem `bank.mt940_saldo`), numerem
    linii i cytatem treści przy KAŻDEJ nierozpoznanej pozycji — nigdy nie
    pomija transakcji po cichu (patrz docstring modułu)."""
    tekst = _dekoduj(zawartosc)
    return _ParserMT940(tekst, zrodlo_pliku).parsuj_wyciagi()


def parsuj(zawartosc: bytes | str, zrodlo_pliku: str) -> list[PozycjaWyciagu]:
    """Płaska lista pozycji z `parsuj_wyciagi` — ten sam parser, ta sama
    kolejność, bez wierszy wyciągów. Zostaje dla wywołań, które sald nie
    potrzebują (testy, dopasowanie pojedynczych pozycji)."""
    return [
        pozycja for wyciag in parsuj_wyciagi(zawartosc, zrodlo_pliku) for pozycja in wyciag.pozycje
    ]
