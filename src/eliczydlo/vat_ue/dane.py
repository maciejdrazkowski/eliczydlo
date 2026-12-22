"""Zbieranie pozycji informacji VAT-UE z rejestru sprzedaży.

Źródło: `rejestr_vat_sprzedaz` (kwoty w PLN ze znakiem korekty, już policzone
przez `rejestr_vat.model.zasilanie_sprzedaz`) złączony z `faktura_sprzedazy`
(numer VAT UE, kraj, rodzaj nabywcy, flaga pośrednika). Kwot nie liczy od
nowa: jedna prawda o podstawie to rejestr.

Rodzaj transakcji rozpoznaje się wyłącznie z kolumn rejestru:
  * `k_21` (stawka 0 WDT, art. 42) — WDT, Grupa1;
  * `k_12` (np II) przy nabywcy `vat_ue` — usługa art. 28b, Grupa3. Np II
    przy nabywcy spoza UE nie jest informacją VAT-UE i jest pomijana, bo
    art. 100 ust. 1 pkt 4 obejmuje tylko podatników UE.

OKRES POZYCJI. Wiersz zwykłej faktury należy do okresu z rejestru. Wiersz
korekty należy do okresu TRANSAKCJI PIERWOTNEJ: idziemy łańcuchem
`koryguje_fakture_id` do korzenia i bierzemy okres jego wiersza rejestru
(doradca, q1a). Okres z kolumny `okres` korekty (który dla TypKorekty 2 to
miesiąc wystawienia korekty) służy JPK/VAT-7, nie informacji podsumowującej.

Odmowy (wyjątek, nie cicha pozycja):
  * WDT bez numeru VAT UE nabywcy (`rodzaj_id != 'vat_ue'`);
  * ujemna suma pozycji po stronie kontrahenta: korekta zmniejszająca odnosi
    się do okresu pierwotnego i idzie VAT-UEK, a nie ujemną pozycją;
  * korekta, której korzeń nie ma wiersza w rejestrze (nie wiadomo, za który
    okres ją ująć).

Pozycja zaokrąglona do zera (suma niezerowa groszowo) NIE wchodzi do informacji
i trafia do ostrzeżeń: nie znika po cichu, a pusta pozycja nie jest składana.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal

from eliczydlo.bledy import VatUeError
from eliczydlo.faktury.model import prefiks_vat_ue
from eliczydlo.rejestr_vat import nabycie as rv_nabycie
from eliczydlo.rejestr_vat import przemieszczenia as rv_przemieszczenia
from eliczydlo.vat_ue.model import (
    FLAGA_CO_POWROT,
    FLAGA_POSREDNIK,
    FLAGA_USLUGA,
    FLAGA_ZWYKLA,
    GRUPA_CALL_OFF,
    GRUPA_USL,
    GRUPA_WDT,
    GRUPA_WNT,
    Klucz,
    klucz_sortowania,
    zaokr_do_zlotych,
)

#: Zabezpieczenie przed cyklem w `koryguje_fakture_id` (korekta korekty to
#: zwykle jeden–dwa poziomy; powyżej tej głębokości to błąd danych).
_MAKS_GLEBOKOSC_KOREKT = 50


@dataclass(frozen=True)
class StanInformacji:
    """Pełny stan informacji za okres: kwoty w pełnych złotych, pozycje
    posortowane deterministycznie, bez pozycji zerowych. `ostrzezenia` mówią o
    pozycjach, które po zaokrągleniu wypadły do zera."""

    okres: str
    pozycje: dict[Klucz, int]
    ostrzezenia: tuple[str, ...] = field(default=())


_SQL_REJESTR = """
SELECT r.faktura_sprzedazy_id, r.okres, r.dowod_sprzedazy, r.k_21, r.k_12,
       f.nabywca_nip, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, f.vat_ue_posrednik,
       f.koryguje_fakture_id
FROM rejestr_vat_sprzedaz r
JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id
WHERE r.k_21 IS NOT NULL OR r.k_12 IS NOT NULL
ORDER BY r.id
"""


def zbierz(conn: sqlite3.Connection, okres: str) -> StanInformacji:
    """Stan informacji VAT-UE za `okres` ('RRRR-MM') z rejestru sprzedaży."""
    rv_przemieszczenia.sprawdz_zaleglosci(conn, okres)
    sumy: dict[Klucz, Decimal] = {}
    # WDT wchodzi do informacji za miesiąc powstania obowiązku (art. 100 ust. 3 ustawy o VAT), także gdy
    # podatnik rozlicza się kwartalnie. Dowód wywozu decyduje tylko o stawce 0 %, nie o miesiącu.
    wiersze_wywozu, _ = rv_nabycie.wywoz_do_okresu(
        conn, okres, kwartalny=rv_nabycie.okres_kwartalny(conn, okres)
    )
    wdt_zerowe = {w["faktura_sprzedazy_id"] for w, kwoty in wiersze_wywozu if "k_21" in kwoty}
    for (faktura_id, okres_wiersza, dowod, k_21, k_12, nip, kod_kraju, rodzaj_id,
         posrednik, koryguje) in conn.execute(_SQL_REJESTR).fetchall():
        if k_21 is not None and koryguje is None:
            if faktura_id in wdt_zerowe:
                okres_pozycji = okres
            else:
                # WDT bez dowodu za ten okres nie wchodzi do informacji, ale usługa np II z tej samej faktury
                # (k_12) należy do miesiąca wiersza i zostaje (art. 100 ust. 1 pkt 4 ustawy o VAT).
                k_21 = None
                okres_pozycji = okres_wiersza
        else:
            okres_pozycji = okres_wiersza if koryguje is None else _okres_korzenia(conn, faktura_id)
        if okres_pozycji != okres:
            continue
        if rodzaj_id == "vat_ue" and kod_kraju == "PL" and (k_21 is not None or k_12 is not None):
            raise VatUeError(
                f"Faktura {dowod} ma nabywcę z numerem VAT UE PL. Informacja VAT-UE "
                "obejmuje tylko nabywców z innych państw członkowskich. Popraw rodzaj "
                "nabywcy na fakturze.",
                kod="vat_ue.nabywca_krajowy",
            )
        # Usługa art. 28b i WDT wymagają nabywcy z innego państwa UE, niezależnie
        # od tego, jak rejestr oznaczył kolumnę. Kryterium to dane nabywcy.
        if k_21 is not None:
            if rodzaj_id != "vat_ue":
                raise VatUeError(
                    f"WDT na fakturze {dowod} nie ma numeru VAT UE nabywcy "
                    f"(rodzaj identyfikatora: {rodzaj_id!r}). Informacja VAT-UE nie "
                    "wykazuje takiej dostawy bez numeru. Uzupełnij numer VAT UE na "
                    "fakturze albo popraw jej stawkę.",
                    kod="vat_ue.brak_numeru_vat_ue",
                )
            flaga = FLAGA_POSREDNIK if posrednik else FLAGA_ZWYKLA
            _dodaj(sumy, (GRUPA_WDT, prefiks_vat_ue(kod_kraju), nip, flaga), Decimal(k_21))
        if k_12 is not None and rodzaj_id == "vat_ue":
            _dodaj(sumy, (GRUPA_USL, prefiks_vat_ue(kod_kraju), nip, FLAGA_USLUGA), Decimal(k_12))

    # WNT z rejestru nabyć: kwota to podstawa w złotych po kursie (jak w JPK, K_23).
    for nabycie in rv_nabycie.wiersze_okresu(conn, okres):
        # Migracja 0167 wymusza kod kraju dla WNT, więc warunek nie gubi wierszy.
        if nabycie.rodzaj == "WNT" and nabycie.kod_kraju_tin is not None:
            _dodaj(
                sumy,
                (GRUPA_WNT, nabycie.kod_kraju_tin, nabycie.nr_kontrahenta, FLAGA_ZWYKLA),
                nabycie.netto_pln,
            )

    # Przemieszczenia bez faktury: WDT (art. 13 ust. 3) grupa 1 z numerem VAT UE podatnika w tym
    # kraju, WNT (art. 11 ust. 1) grupa 2. Numer z prefiksem kraju; w kluczu bez prefiksu.
    for p in conn.execute(
        "SELECT rodzaj, kraj, nr_vat_ue, k_21, k_23 FROM rejestr_vat_przemieszczenie "
        "WHERE okres = ? AND rodzaj IN ('wdt', 'wnt') ORDER BY id",
        (okres,),
    ).fetchall():
        rodzaj, kraj, nr_vat, k_21, k_23 = p
        nr = nr_vat[2:]
        if rodzaj == "wdt":
            _dodaj(sumy, (GRUPA_WDT, prefiks_vat_ue(kraj), nr, FLAGA_ZWYKLA), Decimal(k_21))
        else:
            _dodaj(sumy, (GRUPA_WNT, prefiks_vat_ue(kraj), nr, FLAGA_ZWYKLA), Decimal(k_23))

    # Wysyłka do magazynu call-off (art. 13h, grupa 4) nie ma kwoty: klucz dostaje wartość 1 jako
    # znacznik obecności. Okres to miesiąc wysyłki.
    for kraj, nr_nabywcy in conn.execute(
        "SELECT kraj, nr_vat_nabywcy FROM rejestr_vat_call_off WHERE substr(data_wysylki, 1, 7) = ? ORDER BY id",
        (okres,),
    ).fetchall():
        _dodaj(sumy, (GRUPA_CALL_OFF, prefiks_vat_ue(kraj), nr_nabywcy[2:], FLAGA_ZWYKLA), Decimal(1))

    # Powrót towaru z magazynu call-off (art. 13l ust. 2) to osobna pozycja grupy 4 z P_Cd = 2 za miesiąc
    # powrotu (art. 100 ust. 3 pkt 2). Pozycja wysyłki z jej miesiąca zostaje bez zmian, bo powrot dotyczy
    # tylko części wartości, a reszta wysyłki nadal jest otwarta.
    for kraj, nr_nabywcy in conn.execute(
        "SELECT c.kraj, c.nr_vat_nabywcy FROM rejestr_vat_call_off_zdarzenie z "
        "JOIN rejestr_vat_call_off c ON c.id = z.call_off_id "
        "WHERE z.rodzaj = 'powrot' AND substr(z.data, 1, 7) = ? ORDER BY z.id",
        (okres,),
    ).fetchall():
        _dodaj(sumy, (GRUPA_CALL_OFF, prefiks_vat_ue(kraj), nr_nabywcy[2:], FLAGA_CO_POWROT), Decimal(1))

    ostrzezenia: list[str] = []
    pozycje: dict[Klucz, int] = {}
    for klucz in sorted(sumy, key=klucz_sortowania):
        suma = sumy[klucz]
        if suma < 0:
            raise VatUeError(
                f"Suma pozycji {klucz[0]} dla kontrahenta {klucz[1]} {klucz[2]} za {okres} "
                f"wynosi {suma} zł, czyli jest ujemna. Korekta zmniejszająca idzie do "
                "okresu pierwotnego przez VAT-UEK, nie ujemną pozycją tego okresu.",
                kod="vat_ue.ujemna_pozycja",
            )
        kwota = zaokr_do_zlotych(suma)
        if kwota == 0:
            ostrzezenia.append(
                f"Pozycja {klucz[0]} {klucz[1]} {klucz[2]} za {okres} ma sumę {suma} zł "
                "i po zaokrągleniu do pełnych złotych daje 0: nie wchodzi do informacji. "
                "Sprawdź, czy kwota jest właściwa."
            )
            continue
        pozycje[klucz] = kwota
    return StanInformacji(okres=okres, pozycje=pozycje, ostrzezenia=tuple(ostrzezenia))


def _okres_korzenia(conn: sqlite3.Connection, faktura_id: int) -> str:
    """Okres wiersza rejestru faktury pierwotnej, do której prowadzi łańcuch
    `koryguje_fakture_id` od `faktura_id` (korekta korekty dochodzi do korzenia)."""
    biezaca = faktura_id
    for _ in range(_MAKS_GLEBOKOSC_KOREKT):
        wiersz = conn.execute(
            "SELECT koryguje_fakture_id FROM faktura_sprzedazy WHERE id = ?", (biezaca,)
        ).fetchone()
        if wiersz is None:
            raise VatUeError(
                f"Korekta wskazuje fakturę id={biezaca}, której nie ma w bazie.",
                kod="vat_ue.korekta_bez_korzenia",
            )
        if wiersz[0] is None:
            break
        biezaca = wiersz[0]
    else:
        raise VatUeError(
            f"Łańcuch korekt od faktury id={faktura_id} jest dłuższy niż {_MAKS_GLEBOKOSC_KOREKT} "
            "ogniw albo zapętlony. Popraw dane faktur korygujących.",
            kod="vat_ue.korekta_bez_korzenia",
        )
    rejestr = conn.execute(
        "SELECT okres FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (biezaca,)
    ).fetchone()
    if rejestr is None:
        raise VatUeError(
            f"Korekta (faktura id={faktura_id}) wskazuje fakturę pierwotną id={biezaca} "
            "bez wiersza w rejestrze VAT: nie wiadomo, za który okres ją ująć.",
            kod="vat_ue.korekta_bez_korzenia",
        )
    return rejestr[0]


def _dodaj(sumy: dict[Klucz, Decimal], klucz: Klucz, kwota: Decimal) -> None:
    sumy[klucz] = sumy.get(klucz, Decimal("0")) + kwota
