"""Raport dobowy z kasy rejestrującej (oznaczenie RO) w rejestrze VAT sprzedaży.

Sprzedaż zaewidencjonowana kasą nie ma faktury, więc raport nie ma wiersza
`rejestr_vat_sprzedaz`. Zapisuje się go w `rejestr_vat_raport_kasy` (migracja 0140),
a `jpk` czyta go jako dowód RO z numerem kontrahenta BRAK.

Człowiek wpisuje sumę brutto z raportu kasy i stawkę VAT tej sprzedaży. Program liczy
netto (brutto podzielone przez 1 + stawka, zaokrąglone do grosza) i podatek (brutto
minus netto). Brak stawki albo kwoty to odmowa, nie wartość domyślna.

Próg zwolnienia z obowiązku kas (`rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM`) liczy
się tutaj z sumy sprzedaży konsumentom w roku, netto (bez VAT, DU/2024/1902 § 3 ust. 3 pkt 2):
raportów RO oraz faktur do nabywców bez NIP (`brak_id`). Program nie zna sprzedaży bez paragonu
i faktury, więc suma jest dolną granicą; ocena mówi wyłącznie o tym, co wpisano. Pozycje progu
składa `pozycje_limitu`, z której korzystają skrzynka i ostrzeżenie przy zapisie RO.

Błędny raport nie znika z rejestru: `storno` wpisuje wiersz z kwotami ze znakiem minus w miesiącu raportu,
bo korekta ewidencji dotyczy okresu błędu (art. 109 ust. 3e ustawy o VAT). `usun` działa tylko w otwartym miesiącu
i odmawia, gdy raport ma storno.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.transakcja import transakcja
from eliczydlo.faktury.model import STAWKI_RAPORTU_KASY
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki.momenty import okres_miesieczny

_GROSZ = Decimal("0.01")

#: Kolumna podstawy i kolumna podatku rejestru sprzedaży dla stawki, wg `SprzedazWiersz` w `JPK_V7M(3)_schemat.xsd`
#: (dla 23, 8 i 5 jak w dokumencie wewnętrznym). Zwolniona (K_10) i 0 % (K_13) nie mają kolumny podatku: netto to brutto.
_KOLUMNY_STAWKI: dict[str, tuple[str, str | None]] = {
    "23": ("k_19", "k_20"),
    "8": ("k_17", "k_18"),
    "5": ("k_15", "k_16"),
    "0": ("k_13", None),
    "zw": ("k_10", None),
}

#: Kolumny K_xx wiersza raportu w kolejności tabeli (migracja 0494), ta sama lista w zapisie i w storno.
_KOLUMNY_K_RAPORTU = ("k_10", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20")

#: Statusy faktur, które faktycznie weszły do obrotu (jak w rejestrze sprzedaży).
_STATUSY_WYSTAWIONE: tuple[str, ...] = ("przyjeta", "wyslana", "offline")


@dataclass(frozen=True)
class RaportKasy:
    """Zwalidowany raport gotowy do zapisu: kwoty w groszach jako Decimal."""

    data_raportu: date
    stawka: str
    brutto: Decimal
    netto: Decimal
    podatek: Decimal

    @property
    def okres(self) -> str:
        return okres_miesieczny(self.data_raportu)

    @property
    def kwoty(self) -> dict[str, Decimal]:
        """K_xx dla stawki: podstawa, a przy 23, 8 i 5 % także podatek."""
        kolumna_podstawy, kolumna_podatku = _KOLUMNY_STAWKI[self.stawka]
        if kolumna_podatku is None:
            return {kolumna_podstawy: self.netto}
        return {kolumna_podstawy: self.netto, kolumna_podatku: self.podatek}


def _zaokr(kwota: Decimal) -> Decimal:
    return kwota.quantize(_GROSZ, rounding=ROUND_HALF_UP)


def _odmowa(tekst: str) -> NieprawidloweDaneError:
    return NieprawidloweDaneError(tekst, kod="rejestr_vat.raport_kasy")


def stawka_w_napisie(stawka: str) -> str:
    """Stawka w zdaniu dla użytkownika: `23 %`, `0 %`, a zwolniona `zw` bez znaku % (zw nie jest procentem)."""
    return stawka if stawka == "zw" else f"{stawka} %"


def przygotuj(*, data_raportu: date, stawka: str, brutto: Decimal) -> RaportKasy:
    """Waliduje raport i liczy netto oraz podatek. Stawka spoza STAWKI_RAPORTU_KASY (23, 8, 5, 0 i zw) i kwota
    niedodatnia to odmowa: program nie zgaduje stawki z raportu zbiorczego."""
    if stawka not in STAWKI_RAPORTU_KASY:
        raise _odmowa(
            f"Stawka VAT {stawka!r} nie jest obsługiwana w raporcie kasy. "
            f"Dopuszczone: {', '.join(STAWKI_RAPORTU_KASY)}."
        )
    if brutto <= 0:
        raise _odmowa("Kwota brutto z raportu kasy musi być większa od zera.")
    if brutto != _zaokr(brutto):
        # Podatek to brutto minus netto, więc kwota z trzecim miejscem po przecinku trafia do K_xx
        # bez zaokrąglenia i JPK_V7M odrzuca cały miesiąc (TKwotowy: dwa miejsca).
        raise _odmowa(f"Kwota brutto {brutto} zł ma więcej niż dwa miejsca po przecinku. Wpisz kwotę co do grosza.")
    if stawka == "zw":
        # Zwolniona nie ma VAT, więc netto to brutto (K_10 przyjmuje kwotę bez podatku).
        netto = brutto
    else:
        netto = _zaokr(brutto * Decimal("100") / (Decimal("100") + Decimal(stawka)))
    return RaportKasy(
        data_raportu=data_raportu,
        stawka=stawka,
        brutto=brutto,
        netto=netto,
        podatek=brutto - netto,
    )


def zapisz(
    conn: sqlite3.Connection, raport: RaportKasy, *, potwierdzona_druga_kasa: bool = False
) -> tuple[int, str]:
    """Zapisuje raport i nadaje mu numer `RO/RRRR/NNNN` w roku raportu.
    Zwraca (id wiersza, numer dokumentu).

    Ten sam dzień, stawka i kwota to albo ten sam raport wpisany drugi raz (JPK_V7M podwoiłby
    sprzedaż), albo druga kasa z tą samą kwotą. Po danych nie da się ich odróżnić, więc zapis
    przechodzi tylko po jawnym potwierdzeniu, że to druga kasa."""
    rok = raport.data_raportu.year
    with transakcja(conn):
        if not potwierdzona_druga_kasa:
            for dowod_istniejacy, brutto_istniejacy in conn.execute(
                "SELECT dowod_sprzedazy, brutto FROM rejestr_vat_raport_kasy WHERE data_raportu = ? AND stawka = ?",
                (raport.data_raportu.isoformat(), raport.stawka),
            ).fetchall():
                if Decimal(brutto_istniejacy) == raport.brutto:
                    raise _odmowa(
                        f"Raport z {raport.data_raportu.isoformat()} na stawkę {stawka_w_napisie(raport.stawka)} z kwotą "
                        f"{raport.brutto} zł już jest w rejestrze ({dowod_istniejacy}). Jeśli to ten sam "
                        "raport wpisany drugi raz, nie wpisuj go: podwoiłby sprzedaż w JPK_V7M. Jeśli to "
                        "druga kasa z tą samą kwotą, potwierdź to (`--potwierdzam-druga-kase`, w oknie pole "
                        "potwierdzenia, na stronie zaznaczenie)."
                    )
        dowod = _nastepny_dowod(conn, rok)
        kolumny_k = {k: str(v) for k, v in raport.kwoty.items()}
        cur = conn.execute(
            """
            INSERT INTO rejestr_vat_raport_kasy (
                okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
                k_10, k_13, k_15, k_16, k_17, k_18, k_19, k_20
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raport.okres,
                dowod,
                raport.data_raportu.isoformat(),
                raport.stawka,
                str(raport.brutto),
                str(raport.netto),
                str(raport.podatek),
                *(kolumny_k.get(k) for k in _KOLUMNY_K_RAPORTU),
            ),
        )
        rejestr_id = wymagany_lastrowid(cur)
        # Zapis raportu to wiersz, którego nic nie poprawia; bez śladu nie da się ustalić, kto i kiedy
        # wpisał sprzedaż do JPK. Wpis idzie w tej samej transakcji co INSERT.
        core_dziennik.zapisz(
            conn,
            operacja="zapis_raportu_kasy",
            encja="rejestr_vat_raport_kasy",
            encja_id=rejestr_id,
            dane_po={
                "dowod": dowod,
                "okres": raport.okres,
                "data_raportu": raport.data_raportu.isoformat(),
                "stawka": raport.stawka,
                "brutto": str(raport.brutto),
                "netto": str(raport.netto),
                "podatek": str(raport.podatek),
                **kolumny_k,
            },
        )
        return rejestr_id, dowod


def _nastepny_dowod(conn: sqlite3.Connection, rok: int) -> str:
    """Następny numer `RO/RRRR/NNNN` w roku: najwyższy z tabeli i z dziennika usunięć. Numer usuniętego
    raportu nie wraca, bo raport mógł już trafić do deklaracji i kolejny raport nie może dostać jego numeru."""
    numery = [
        int(dowod.rsplit("/", 1)[1])
        for (dowod,) in conn.execute(
            "SELECT dowod_sprzedazy FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy LIKE ?",
            (f"RO/{rok:04d}/%",),
        ).fetchall()
    ]
    numery += [
        int(json.loads(dane)["dowod"].rsplit("/", 1)[1])
        for (dane,) in conn.execute(
            "SELECT dane_przed FROM dziennik_zdarzen WHERE operacja = 'usuniecie_raportu_kasy' "
            "AND dane_przed LIKE ?",
            (f'%"dowod": "RO/{rok:04d}/%',),
        ).fetchall()
    ]
    return f"RO/{rok:04d}/{max(numery, default=0) + 1:04d}"


def storno(conn: sqlite3.Connection, dowod: str, data_storna: date) -> tuple[int, str]:
    """Wpisuje storno raportu `dowod`: nowy wiersz RO z kwotami ze znakiem minus, na tę samą stawkę.
    Wiersz dostaje okres i dzień stornowanego raportu: korekta ewidencji dotyczy miesiąca błędu, a storno
    wpisane w innym miesiącu zostawiłoby błędną sprzedaż w JPK za swój okres i zaniżyło inny. Data storna
    trafia do dziennika zdarzeń. Oryginał zostaje w tabeli, bo jego JPK mógł już pójść do urzędu.
    Raport można stornować raz, a storno nie stornuje się. Po stornie zapis przyjmuje poprawny raport z tego dnia
    także w zamkniętym miesiącu (`ma_stornowany_raport`). Zwraca (id wiersza, numer storna `RO/RRRR/NNNN`)."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT okres, data_raportu, stawka, brutto, netto, podatek, koryguje_dowod, "
            "k_10, k_13, k_15, k_16, k_17, k_18, k_19, k_20 FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?",
            (dowod,),
        ).fetchone()
        if wiersz is None:
            raise _odmowa(f"Nie ma raportu kasy o numerze {dowod}. Nic nie stornowano.")
        okres, data_raportu, stawka, brutto, netto, podatek, koryguje, *kolumny_k = wiersz
        if koryguje is not None:
            raise _odmowa(
                f"{dowod} jest storno raportu {koryguje}, a storna storna nie wpisuje się. Nic nie stornowano."
            )
        if data_storna < date.fromisoformat(data_raportu):
            raise _odmowa(
                f"Data storna {data_storna.isoformat()} jest wcześniejsza niż dzień raportu {data_raportu}."
            )
        stornujacy = conn.execute(
            "SELECT dowod_sprzedazy FROM rejestr_vat_raport_kasy WHERE koryguje_dowod = ?", (dowod,)
        ).fetchone()
        if stornujacy is not None:
            raise _odmowa(f"Raport {dowod} jest już stornowany ({stornujacy[0]}). Drugiego storna nie wpisuje się.")
        numer = _nastepny_dowod(conn, data_storna.year)
        cur = conn.execute(
            """
                INSERT INTO rejestr_vat_raport_kasy (
                okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek,
                k_10, k_13, k_15, k_16, k_17, k_18, k_19, k_20, koryguje_dowod
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                okres,
                numer,
                data_raportu,
                stawka,
                str(Decimal("0") - Decimal(brutto)),
                str(Decimal("0") - Decimal(netto)),
                str(Decimal("0") - Decimal(podatek)),
                *(None if k is None else str(Decimal("0") - Decimal(k)) for k in kolumny_k),
                dowod,
            ),
        )
        rejestr_id = wymagany_lastrowid(cur)
        core_dziennik.zapisz(
            conn,
            operacja="rejestr_vat.raport_kasy.storno",
            encja="rejestr_vat_raport_kasy",
            encja_id=rejestr_id,
            dane_po={
                "dowod": numer,
                "koryguje": dowod,
                "okres": okres,
                "data_raportu": data_raportu,
                "data_storna": data_storna.isoformat(),
                "stawka": stawka,
                "brutto": str(Decimal("0") - Decimal(brutto)),
                "netto": str(Decimal("0") - Decimal(netto)),
                "podatek": str(Decimal("0") - Decimal(podatek)),
            },
        )
    return rejestr_id, numer


def _sprzedaz_miesieczna(conn: sqlite3.Connection, rok: int) -> dict[str, Decimal]:
    """Netto sprzedaży konsumentom roku `rok` po miesiącach (`RRRR-MM`): raporty RO oraz faktury do nabywcy
    bez NIP (`brak_id`) wystawione i przyjęte w tym roku. Faktury liczą się tylko w PLN i bez faktury do paragonu:
    walutowa sprzedaż konsumentowi bez NIP to sprzedaż poza krajem (art. 2 pkt 22 ustawy o VAT), a faktura do paragonu
    jest już w raporcie RO. Storno (`koryguje_dowod`) idzie do miesiąca raportu,
    który równoważy, więc pomyłka zapisana w miesiącu X nie przekracza progu w żadnym innym miesiącu. Sumuje się w Pythonie, bo kwoty są w TEXT,
    a SQLite sumuje je jako zmiennoprzecinkowe."""
    wiersze = [
        *conn.execute(
            "SELECT COALESCE(p.okres, r.okres), r.netto FROM rejestr_vat_raport_kasy AS r "
            "LEFT JOIN rejestr_vat_raport_kasy AS p ON p.dowod_sprzedazy = r.koryguje_dowod "
            "WHERE COALESCE(p.okres, r.okres) LIKE ?",
            (f"{rok:04d}-%",),
        ).fetchall(),
        *conn.execute(
            "SELECT substr(data_wystawienia, 1, 7), netto FROM faktura_sprzedazy WHERE nabywca_rodzaj_id = 'brak_id' "
            f"AND status IN ({', '.join('?' for _ in _STATUSY_WYSTAWIONE)}) "
            "AND substr(data_wystawienia, 1, 4) = ? AND waluta = 'PLN' AND faktura_do_paragonu = 0",
            (*_STATUSY_WYSTAWIONE, f"{rok:04d}"),
        ).fetchall(),
    ]
    miesieczne: dict[str, Decimal] = {}
    for okres, netto in wiersze:
        if netto is not None:
            miesieczne[okres] = miesieczne.get(okres, Decimal("0")) + Decimal(netto)
    return miesieczne


def sprzedaz_konsumentom(conn: sqlite3.Connection, rok: int) -> Decimal:
    """Suma netto sprzedaży konsumentom w roku (patrz `_sprzedaz_miesieczna`). Próg zwolnienia liczy się bez VAT
    (DU/2024/1902 § 3 ust. 3 pkt 2)."""
    return sum(_sprzedaz_miesieczna(conn, rok).values(), Decimal("0"))


def _dni_roku(rok: int) -> int:
    return (date(rok, 12, 31) - date(rok, 1, 1)).days + 1


def koniec_zwolnienia(miesiac: str) -> date:
    """Pierwszy dzień trzeciego miesiąca po `miesiac` (RRRR-MM): zwolnienie traci moc po upływie dwóch miesięcy
    następujących po miesiącu przekroczenia (DU/2024/1902 § 5 ust. 1 pkt 1 i pkt 2), więc od tego dnia kasa jest wymagana."""
    rok, nr = int(miesiac[:4]), int(miesiac[5:7])
    return date(rok + (nr + 2) // 12, (nr + 2) % 12 + 1, 1)


def limit_obowiazuje(rok: int) -> bool:
    """Czy próg sprzedaży konsumentom jest w rejestrze reguł na 1 stycznia `rok`."""
    dzien = date(rok, 1, 1)
    return any(
        r.klucz == rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM and r.obowiazuje(dzien) for r in rejestr_regul.REGULY
    )


def _prog_pelny(rok: int) -> Decimal:
    """Pełny próg (zł netto) z rejestru reguł na 1 stycznia `rok`: roku, którego dotyczy zwolnienie."""
    return rejestr_regul.wartosc(rejestr_regul.KASY_LIMIT_SPRZEDAZY_KONSUMENTOM, date(rok, 1, 1))


def prog_roku(rok: int, data_rozpoczecia: date | None, prog: Decimal) -> Decimal:
    """Próg (zł netto) sprzedaży konsumentom w roku `rok`.

    Podatnik, który zaczął działalność w tym roku, ma próg w proporcji do dni od `data_rozpoczecia` do 31 grudnia
    wobec dni roku: § 3 ust. 1 pkt 2 (DU/2024/1902) mówi o okresie wykonywania czynności w danym roku podatkowym,
    więc próg jest jeden na cały rok, a nie osobny na koniec każdego miesiąca. Program nie zna dnia pierwszej
    sprzedaży konsumentom, więc liczy od początku działalności, a pozycja to mówi. `prog` to pełny próg roku
    zwolnienia (`_prog_pelny`); brak daty albo start w innym roku zwraca go bez zmian."""
    if data_rozpoczecia is None or data_rozpoczecia.year != rok:
        return prog
    return prog * ((date(rok, 12, 31) - data_rozpoczecia).days + 1) / _dni_roku(rok)


def sprzedaz_poza_zwolnieniem(
    conn: sqlite3.Connection, rok: int, data_rozpoczecia: date | None
) -> Decimal | None:
    """Sprzedaż konsumentom z roku `rok - 1`, gdy przekroczyła próg zwolnienia na rok `rok` (DU/2024/1902 § 3 ust. 1
    pkt 1 i 2): wtedy zwolnienie z obowiązku kas na ten rok nie przysługuje. Dla podatnika, który zaczął działalność
    w `rok - 1`, próg jest w proporcji do dni tego roku. `None`, gdy sprzedaż mieści się w progu albo zwolnienie w ogóle
    nie obowiązuje w `rok` (wtedy nie ma czego pilnować, a raport kasy ma się zapisać bez względu na rok)."""
    if not limit_obowiazuje(rok):
        return None
    poprzedni = sprzedaz_konsumentom(conn, rok - 1)
    prog = prog_roku(rok - 1, data_rozpoczecia, _prog_pelny(rok))
    return poprzedni if poprzedni > prog else None


def miesiac_przekroczenia_konsumentom(
    conn: sqlite3.Connection, rok: int, data_rozpoczecia: date | None
) -> str | None:
    """Pierwszy miesiąc `RRRR-MM` roku `rok`, w którym narastająca sprzedaż konsumentów przekroczyła próg
    roku (`prog_roku`, DU/2024/1902 § 5 ust. 1). `None`, gdy nie przekroczyła albo zwolnienie w `rok` nie obowiązuje."""
    if not limit_obowiazuje(rok):
        return None
    prog = prog_roku(rok, data_rozpoczecia, _prog_pelny(rok))
    narastajaco = Decimal("0")
    miesieczne = _sprzedaz_miesieczna(conn, rok)
    for okres in sorted(miesieczne):
        narastajaco += miesieczne[okres]
        if narastajaco > prog:
            return okres
    return None


@dataclass(frozen=True)
class PozycjaLimitu:
    """Pozycja o progu zwolnienia z obowiązku kas. Skrzynka i ostrzeżenie przy zapisie RO pokazują tę samą treść."""

    identyfikator: str
    tytul: str
    zdanie: str
    naprawa: str


def _paragraf_zwolnienia(data_rozpoczecia: date | None, rok: int) -> str:
    """Przepis § 5 dla sprzedaży roku `rok`: podatnik rozpoczęty w tym roku ma pkt 2 (próg w proporcji)."""
    if data_rozpoczecia is not None and data_rozpoczecia.year == rok:
        return "§ 5 ust. 1 pkt 2"
    return "§ 5 ust. 1 pkt 1"


def _paragraf_progu(data_rozpoczecia: date | None, rok: int) -> str:
    """Przepis § 3 ust. 1 dla sprzedaży roku `rok`: podatnik rozpoczęty w tym roku ma pkt 2 (próg w proporcji)."""
    if data_rozpoczecia is not None and data_rozpoczecia.year == rok:
        return "§ 3 ust. 1 pkt 2"
    return "§ 3 ust. 1 pkt 1"


def _dopisek_proporcji(data_rozpoczecia: date | None, rok: int) -> str:
    if data_rozpoczecia is None or data_rozpoczecia.year != rok:
        return ""
    return (
        f" Podatnik rozpoczął działalność {data_rozpoczecia:%d.%m.%Y}, więc próg liczy się w proporcji do dni od tej "
        "daty do 31 grudnia (DU/2024/1902 § 3 ust. 1 pkt 1 albo 2). Liczono od początku działalności, a nie od pierwszej sprzedaży "
        "konsumentom."
    )


def _termin_z_przepisu_5(miesiac: str, paragraf: str, rok_bez_zwolnienia: int) -> str:
    """Zdanie dla przekroczenia w listopadzie albo grudniu: termin z § 5 wypada w roku następnym, a § 3 ust. 1 pkt 1
    można czytać ostrzej, więc jedno zdanie mówi, która data jest bezpieczna."""
    return (
        f"Przekroczenie w {miesiac[5:7]}.{miesiac[:4]} daje termin z {paragraf} od "
        f"{koniec_zwolnienia(miesiac):%d.%m.%Y}, ale § 3 ust. 1 pkt 1 można czytać ostrzej, więc bezpiecznie jest "
        f"mieć kasę od 1 stycznia {rok_bez_zwolnienia} r."
    )


def pozycje_limitu(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[PozycjaLimitu, ...]:
    """Pozycje o zwolnieniu z obowiązku prowadzenia kas w roku `rok`. Jedna funkcja dla skrzynki i dla ostrzeżenia
    przy zapisie RO, więc liczby i tekst są jedne.

    (a) Sprzedaż konsumentom roku `rok - 1` powyżej progu: zwolnienia nie ma od 1 stycznia `rok` (§ 3 ust. 1 pkt 1).
    (b) Narastająco w `rok` przekroczenie w miesiącu M: zwolnienie traci moc od pierwszego dnia M+3 (§ 5 ust. 1).
        Gdy (a) obowiązuje, (b) się pomija: zwolnienia w `rok` i tak nie ma (N6).
    (c) Sprzedaż w `rok` powyżej progu: zwolnienia nie ma od 1 stycznia `rok + 1`. Gdy przekroczenie wypadło w
        listopadzie albo grudniu, (b) i (c) to jedna pozycja z terminem z § 5 i zdaniem o bezpiecznej dacie (N5).
    Bez daty rozpoczęcia działalności program nie liczy proporcji i mówi o tym (N11)."""
    try:
        data_rozpoczecia: date | None = cfg.data_rozpoczecia
    except (KonfiguracjaError, KeyError):
        # Pusta data to `KonfiguracjaError`, brak sekcji [dzialalnosc] to `KeyError`; oba znaczą brak daty.
        data_rozpoczecia = None
    pozycje: list[PozycjaLimitu] = []
    if (
        data_rozpoczecia is None
        and limit_obowiazuje(rok)
        and (sprzedaz_konsumentom(conn, rok) > 0 or sprzedaz_konsumentom(conn, rok - 1) > 0)
    ):
        pozycje.append(
            PozycjaLimitu(
                f"kasy-limit-bez-daty:{rok}",
                "Limit kas bez daty rozpoczęcia działalności",
                "W config.toml [dzialalnosc] data_rozpoczecia nie ma daty, więc program nie liczy progu w proporcji "
                f"dla podatnika, który rozpoczął działalność w {rok} r. albo w {rok - 1} r. Liczy próg pełny "
                f"{formatuj_kwote(_prog_pelny(rok))} zł, dla takiego podatnika za wysoki: "
                "wynik może być za łagodny.",
                "Wpisz datę rozpoczęcia działalności (z CEIDG albo KRS) w config.toml [dzialalnosc] data_rozpoczecia.",
            )
        )
    prev = sprzedaz_poza_zwolnieniem(conn, rok, data_rozpoczecia)
    miesiac = miesiac_przekroczenia_konsumentom(conn, rok, data_rozpoczecia)
    nastepny = sprzedaz_poza_zwolnieniem(conn, rok + 1, data_rozpoczecia)
    nov_dec = miesiac is not None and miesiac[5:] in ("11", "12")
    # Listopadowe albo grudniowe przekroczenie z pozycją na rok następny to jedna pozycja z terminem z § 5. Dla
    # podatnika rozpoczętego w tym roku tę pozycję niesie przypomnienie za rok rozpoczęcia (utrata od tego terminu,
    # z progiem proporcjonalnym), a pozycja na rok następny jej nie zastępuje.
    jedna_z_terminem = nastepny is not None and nov_dec
    startujacy = data_rozpoczecia is not None and data_rozpoczecia.year == rok
    if prev is not None:
        miesiac_poprzedni = miesiac_przekroczenia_konsumentom(conn, rok - 1, data_rozpoczecia)
        zdanie = (
            f"Sprzedaż konsumentów w {rok - 1} r. wyniosła {formatuj_kwote(prev)} zł, powyżej "
            f"{formatuj_kwote(prog_roku(rok - 1, data_rozpoczecia, _prog_pelny(rok)))} zł. "
            f"Zwolnienie z obowiązku prowadzenia kas nie przysługuje w {rok} r. "
            f"(DU/2024/1902 {_paragraf_progu(data_rozpoczecia, rok - 1)}) "
            "Suma jest dolną granicą: program liczy raporty RO i faktury do nabywców bez NIP."
            + _dopisek_proporcji(data_rozpoczecia, rok - 1)
        )
        if miesiac_poprzedni is not None and miesiac_poprzedni[5:] in ("11", "12"):
            zdanie += " " + _termin_z_przepisu_5(
                miesiac_poprzedni, _paragraf_zwolnienia(data_rozpoczecia, rok - 1), rok
            )
        pozycje.append(
            PozycjaLimitu(
                f"kasy-limit:{rok}",
                f"Brak zwolnienia z kas w {rok} r.",
                zdanie,
                f"Od 1 stycznia {rok} r. zapewnij kasę rejestrującą i wpisuj dobowe raporty RO.",
            )
        )
    elif miesiac is not None and (startujacy or not jedna_z_terminem):
        pozycje.append(_pozycja_utraty(rok, miesiac, data_rozpoczecia))
    if nastepny is not None and not (jedna_z_terminem and startujacy):
        pozycje.append(_pozycja_nastepnego_roku(rok, nastepny, data_rozpoczecia, miesiac))
    return tuple(pozycje)


def _pozycja_utraty(rok: int, miesiac: str, data_rozpoczecia: date | None) -> PozycjaLimitu:
    """(b): narastające przekroczenie w `rok` w miesiącu `miesiac`; zwolnienie traci moc od pierwszego dnia M+3."""
    prog = prog_roku(rok, data_rozpoczecia, _prog_pelny(rok))
    od = koniec_zwolnienia(miesiac)
    zdanie = (
        f"Sprzedaż konsumentów narastająco w {rok} r. przekroczyła {formatuj_kwote(prog)} zł w "
        f"{miesiac[5:7]}.{miesiac[:4]}. Zwolnienie traci moc po upływie dwóch miesięcy następujących po tym "
        f"miesiącu, czyli od {od:%d.%m.%Y} (DU/2024/1902 {_paragraf_zwolnienia(data_rozpoczecia, rok)})."
        + _dopisek_proporcji(data_rozpoczecia, rok)
    )
    startujacy = data_rozpoczecia is not None and data_rozpoczecia.year == rok
    return PozycjaLimitu(
        f"kasy-limit-narastajaco:{rok}" if startujacy else f"kasy-limit-od:{rok}",
        f"Brak zwolnienia z kas od {od:%d.%m.%Y}",
        zdanie,
        f"Od {od:%d.%m.%Y} zapewnij kasę rejestrującą i wpisuj dobowe raporty RO.",
    )


def _pozycja_nastepnego_roku(
    rok: int, nastepny: Decimal, data_rozpoczecia: date | None, miesiac: str | None
) -> PozycjaLimitu:
    """(c): sprzedaż roku `rok` powyżej progu; w `rok + 1` zwolnienia nie ma."""
    prog = prog_roku(rok, data_rozpoczecia, _prog_pelny(rok + 1))
    poczatek = (
        f"Sprzedaż konsumentów w {rok} r. wyniosła {formatuj_kwote(nastepny)} zł, powyżej {formatuj_kwote(prog)} zł. "
    )
    suma = "Suma jest dolną granicą: program liczy raporty RO i faktury do nabywców bez NIP."
    if miesiac is not None and miesiac[5:] in ("11", "12"):
        od = koniec_zwolnienia(miesiac)
        return PozycjaLimitu(
            f"kasy-limit:{rok + 1}",
            f"Brak zwolnienia z kas od {od:%d.%m.%Y}",
            poczatek
            + _termin_z_przepisu_5(miesiac, _paragraf_zwolnienia(data_rozpoczecia, rok), rok + 1)
            + " "
            + suma
            + _dopisek_proporcji(data_rozpoczecia, rok),
            f"Od 1 stycznia {rok + 1} r. zapewnij kasę rejestrującą i wpisuj dobowe raporty RO.",
        )
    return PozycjaLimitu(
        f"kasy-limit:{rok + 1}",
        f"Brak zwolnienia z kas w {rok + 1} r.",
        poczatek
        + f"Zwolnienie z obowiązku prowadzenia kas nie przysługuje w {rok + 1} r. "
        + suma
        + _dopisek_proporcji(data_rozpoczecia, rok),
        f"Przed 1 stycznia {rok + 1} r. zapewnij kasę rejestrującą i wpisuj dobowe raporty RO.",
    )


def ma_stornowany_raport(conn: sqlite3.Connection, dzien: date) -> bool:
    """Czy w zamkniętym miesiącu można jeszcze wpisać raport z dnia `dzien`. Każde storno (wiersz z
    `koryguje_dowod`, nosi dzień stornowanego raportu) daje jedno miejsce, a każdy zwykły raport z tego dnia je zajmuje,
    jeśli jakieś jest wolne. Liczy się kolejność wierszy, więc raport z drugiej kasy wpisany po zastąpieniu nie
    zajmuje miejsca, które nie jest wolne. Wynik `True` znaczy, że co najmniej jedno miejsce jest wolne."""
    wolne = 0
    for (koryguje,) in conn.execute(
        "SELECT koryguje_dowod FROM rejestr_vat_raport_kasy WHERE data_raportu = ? ORDER BY id",
        (dzien.isoformat(),),
    ):
        if koryguje is not None:
            wolne += 1
        elif wolne > 0:
            wolne -= 1
    return wolne > 0


def okres_raportu(conn: sqlite3.Connection, dowod: str) -> str:
    """Miesiąc raportu o numerze `dowod` (`RO/RRRR/NNNN`), żeby sprawdzić zamknięcie przed usunięciem."""
    wiersz = conn.execute(
        "SELECT okres FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?", (dowod,)
    ).fetchone()
    if wiersz is None:
        raise _odmowa(f"Nie ma raportu kasy o numerze {dowod}. Nic nie usunięto.")
    return str(wiersz[0])


def usun(conn: sqlite3.Connection, dowod: str) -> None:
    """Usuwa raport RO o numerze `dowod`. Ślad w dzienniku zdarzeń zachowuje jego treść
    (numer, dzień, stawkę i kwoty), więc po usunięciu zostaje wiadomo, co i kiedy zniknęło."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT id, okres, data_raportu, stawka, brutto, netto, podatek "
            "FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?",
            (dowod,),
        ).fetchone()
        if wiersz is None:
            raise _odmowa(f"Nie ma raportu kasy o numerze {dowod}. Nic nie usunięto.")
        rejestr_id, okres, data_raportu, stawka, brutto, netto, podatek = wiersz
        if conn.execute("SELECT 1 FROM rejestr_vat_raport_kasy WHERE koryguje_dowod = ?", (dowod,)).fetchone():
            raise _odmowa(f"Raport {dowod} ma storno. Najpierw usuń storno, potem raport.")
        conn.execute("DELETE FROM rejestr_vat_raport_kasy WHERE id = ?", (rejestr_id,))
        core_dziennik.zapisz(
            conn,
            operacja="usuniecie_raportu_kasy",
            encja="rejestr_vat_raport_kasy",
            encja_id=rejestr_id,
            dane_przed={
                "dowod": dowod,
                "okres": okres,
                "data_raportu": data_raportu,
                "stawka": stawka,
                "brutto": brutto,
                "netto": netto,
                "podatek": podatek,
            },
        )
