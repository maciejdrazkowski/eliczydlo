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
  * ujemna suma pozycji po stronie kontrahenta: informacja niesie tylko dodatnie pozycje.
    Korekta zmniejszająca WNT idzie w JPK do okresu przyczyny (art. 30a ust. 1a), a w VAT-UE
    do okresu pierwotnego nabycia, więc po złożeniu informacji zmienia ją VAT-UEK. Gdy suma pozycji kontrahenta
    w miesiącu jest ujemna, odmawiamy całej informacji za ten miesiąc, bez cichego pominięcia pozycji;
  * korekta, której korzeń nie ma wiersza w rejestrze (nie wiadomo, za który
    okres ją ująć).

WDT bez dowodu wywozu za okres (poza pośrednikiem w trójstronnej) nie wchodzi do
pozycji, ale nie znika po cichu: idzie do `wykluczone` z numerem i kwotą, a `generuj`
wymienia ją w ostrzeżeniu; odmawia tylko wtedy, gdy poza takimi dostawami nie ma żadnej
pozycji. Korekta do takiej faktury idzie tym samym tropem.
WDT, która za okres wchodzi ze stawką krajową, a stawki nie ma, nie odmawia: VAT-UE nie niesie stawki krajowej,
więc trafia tylko do `ostrzezenia` z numerem dokumentu. Uwagi o WDT z przemieszczenia (dowód po terminie,
wypadnięcie z okresu) też idą do `ostrzezenia` i nie odmawiają ani informacji, ani korekty.

Pozycja zaokrąglona do zera (suma niezerowa groszowo) NIE wchodzi do informacji
i trafia do ostrzeżeń: nie znika po cichu, a pusta pozycja nie jest składana.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from decimal import Decimal

from eliczydlo.core import odczyt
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
    #: Dostawy WDT z numerem VAT UE nabywcy, które wypadły z okresu (brak dowodu wywozu), i ich korekty.
    #: Nie są pozycjami: `generuj` podaje je w ostrzeżeniach, a `informacja_wymagana` je liczy.
    wykluczone: tuple[str, ...] = field(default=())


_SQL_REJESTR = """
SELECT r.faktura_sprzedazy_id, r.okres, r.dowod_sprzedazy, r.k_21, r.k_12,
       f.nabywca_nip, f.nabywca_kod_kraju, f.nabywca_rodzaj_id, f.vat_ue_posrednik,
       f.koryguje_fakture_id
FROM rejestr_vat_sprzedaz r
JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id
WHERE (r.k_21 IS NOT NULL OR r.k_12 IS NOT NULL) AND (f.status IS NULL OR f.status <> 'odrzucona')
ORDER BY r.id
"""


def _wiersze_rejestru(conn: sqlite3.Connection) -> tuple[sqlite3.Row, ...]:
    """Wiersze rejestru sprzedaży do VAT-UE raz na blok `jeden_odczyt`."""
    return odczyt.raz(("_wiersze_rejestru", id(conn)), lambda: tuple(conn.execute(_SQL_REJESTR).fetchall()))


def zbierz(conn: sqlite3.Connection, okres: str) -> StanInformacji:
    """Stan informacji VAT-UE za `okres` ('RRRR-MM') z rejestru sprzedaży, raz na blok `jeden_odczyt`."""
    return odczyt.raz(("zbierz", id(conn), okres), lambda: _zbierz_z_bazy(conn, okres))


def _zbierz_z_bazy(conn: sqlite3.Connection, okres: str) -> StanInformacji:
    """Szczegóły w `zbierz`."""
    rv_przemieszczenia.sprawdz_zaleglosci(conn, okres)
    sumy: dict[Klucz, Decimal] = {}
    # WDT wchodzi do informacji za miesiąc powstania obowiązku (art. 100 ust. 3 ustawy o VAT), także gdy
    # podatnik rozlicza się kwartalnie. Korekta zostaje w okresie transakcji pierwotnej (`okres_pozycji`). Dowód
    # wywozu na łańcuch decyduje tylko o stawce 0 %, nie o miesiącu.
    zerowe = rv_nabycie.czlonkowie_wywozu_zerowe(conn)
    # Informacja VAT-UE nie niesie stawki krajowej, więc brak stawki nie odmawia tu okresu, a tylko zostawia uwagę.
    _wiersze_wywozu, uwagi_wywozu = rv_nabycie.wywoz_do_okresu(conn, okres, dla_jpk=False)
    pominiete: list[str] = list(uwagi_wywozu)
    wiersze = _wiersze_rejestru(conn)
    wykluczone: list[str] = []
    for (faktura_id, okres_wiersza, dowod, k_21, k_12, nip, kod_kraju, rodzaj_id,
         posrednik, koryguje) in wiersze:
        if koryguje is None:
            okres_pozycji = okres_wiersza
        else:
            _korzen_id, okres_pozycji = _korzen(conn, faktura_id)
        # WDT z numerem VAT UE nabywcy bez dowodu wywozu w terminie wypada z informacji (dowód na łańcuch). Wyjątek:
        # pośrednik w trójstronnej procedurze (art. 136 ust. 1-2 ustawy o VAT), którego towar nie wywozi się z Polski,
        # wchodzi bez dowodu. Korekta do takiej faktury dziedziczy decyzję przez swój okres transakcji pierwotnej.
        if k_21 is not None and not posrednik and faktura_id not in zerowe:
            if okres_pozycji == okres:
                if koryguje is None:
                    wykluczone.append(
                        f"WDT na fakturze {dowod} ({Decimal(k_21)} zł) nie wchodzi do informacji VAT-UE za {okres}: "
                        "brak zapisanego dowodu wywozu w terminie albo stawka krajowa. Wpisz dowód wywozu albo popraw "
                        "stawkę faktury na krajową."
                    )
                else:
                    # Znak kwoty korekty mówi, czy zmniejsza dostawę, czy ją zwiększa.
                    zmiana = "zmniejszenie" if Decimal(k_21) < 0 else "zwiększenie"
                    wykluczone.append(
                        f"Korekta {dowod} ({Decimal(k_21)} zł) nie wchodzi do informacji VAT-UE za {okres}: w łańcuchu "
                        f"nie ma dowodu wywozu w terminie, więc {zmiana} idzie ze stawką krajową."
                    )
            k_21 = None
        if k_21 is not None and okres_pozycji != okres:
            k_21 = None
        # Usługa np II z tej samej faktury (k_12) zostaje, bo należy do miesiąca wiersza (art. 100 ust. 1 pkt 4).
        if k_12 is not None and okres_pozycji != okres:
            k_12 = None
        if k_21 is None and k_12 is None:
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
    # Korekta należy do okresu nabycia pierwotnego, tak jak korekta WDT.
    for nabycie in rv_nabycie.wiersze_okresu(conn, okres, dla_vat_ue=True):
        # Migracja 0167 wymusza kod kraju dla WNT, więc warunek nie gubi wierszy.
        if nabycie.rodzaj == "WNT" and nabycie.kod_kraju_tin is not None:
            # Numer spoza XSD (np. sprzed kontroli przy zapisie) blokuje cały plik, więc odmawiamy z id wiersza.
            if not rv_nabycie.nr_vat_ue_poprawny(nabycie.nr_kontrahenta):
                raise VatUeError(
                    f"WNT z faktury {nabycie.dowod} (id={nabycie.id}) ma numer dostawcy "
                    f"{nabycie.nr_kontrahenta!r}, którego informacja VAT-UE nie przyjmie (do 12 znaków: litery, "
                    "cyfry, + i *). Popraw numer albo usuń to nabycie: rejestr-vat nabycie-usun --id "
                    f"{nabycie.id}.",
                    kod="vat_ue.wnt_zly_numer",
                )
            _dodaj(
                sumy,
                (GRUPA_WNT, nabycie.kod_kraju_tin, nabycie.nr_kontrahenta, FLAGA_ZWYKLA),
                nabycie.netto_pln,
            )

    # Przemieszczenia bez faktury: WDT (art. 13 ust. 3) grupa 1 z numerem VAT UE podatnika w tym kraju, tylko gdy
    # wykazano je w tym okresie ze stawką 0 % (ta sama reguła co dla WDT z faktury). WNT (art. 11 ust. 1) grupa 2.
    # Numer z prefiksem kraju; w kluczu bez prefiksu. Wiersze idą w kolejności id, jak wcześniej.
    wdt_przemieszczen, bez_stawki_przemieszczen = rv_nabycie.wywoz_przemieszczen_do_okresu(conn, okres, dla_jpk=False)
    pominiete.extend(bez_stawki_przemieszczen)
    przemieszczenia: list[tuple[int, str, str, str, Decimal]] = [
        (w["id"], w["kraj"], w["nr_vat_ue"], GRUPA_WDT, kwoty["k_21"])
        for w, kwoty in wdt_przemieszczen
        if "k_21" in kwoty
    ]
    for p_id, kraj, nr_vat, k_23 in conn.execute(
        "SELECT id, kraj, nr_vat_ue, k_23 FROM rejestr_vat_przemieszczenie "
        "WHERE okres = ? AND rodzaj = 'wnt' AND anulowany_powod IS NULL ORDER BY id",
        (okres,),
    ).fetchall():
        przemieszczenia.append((p_id, kraj, nr_vat, GRUPA_WNT, Decimal(k_23)))
    for _id, kraj, nr_vat, grupa, kwota in sorted(przemieszczenia, key=lambda wiersz: wiersz[0]):
        _dodaj(sumy, (grupa, prefiks_vat_ue(kraj), nr_vat[2:], FLAGA_ZWYKLA), kwota)
    # WDT z przemieszczenia bez dowodu w terminie wypada z informacji za okres obowiązku, tak jak WDT z faktury.
    for numer, kwota in rv_nabycie.wdt_przemieszczen_bez_wykazania(conn, okres):
        wykluczone.append(
            f"WDT z przemieszczenia {numer} ({kwota} zł) nie wchodzi do informacji VAT-UE za {okres}: brak "
            "zapisanego dowodu wywozu w terminie. Wpisz dowód (rejestr-vat przemieszczenie-dowod)."
        )
    # Brak dowodu w miesiącu obowiązku jest już w `wykluczone`; tu idą dowód po terminie i wypadnięcie z okresu.
    pominiete.extend(
        rv_nabycie.uwagi_przemieszczen_do_okresu(conn, okres, bez_dowodu=False)
    )

    # Wysyłka do magazynu call-off (art. 13h, grupa 4) nie ma kwoty: klucz niesie obecność (1), a druga
    # wysyłka tego samego nabywcy w tym miesiącu nie zmienia pozycji. Okres to miesiąc wysyłki.
    for kraj, nr_nabywcy in conn.execute(
        "SELECT kraj, nr_vat_nabywcy FROM rejestr_vat_call_off WHERE substr(data_wysylki, 1, 7) = ? AND anulowany_powod IS NULL ORDER BY id",
        (okres,),
    ).fetchall():
        _ustaw_obecnosc(sumy, (GRUPA_CALL_OFF, prefiks_vat_ue(kraj), nr_nabywcy[2:], FLAGA_ZWYKLA))

    # Powrót towaru z magazynu call-off (art. 13l ust. 2) to osobna pozycja grupy 4 z P_Cd = 2 za miesiąc
    # powrotu (art. 100 ust. 3 pkt 2). Pozycja wysyłki z jej miesiąca zostaje bez zmian, bo powrot dotyczy
    # tylko części wartości, a reszta wysyłki nadal jest otwarta.
    for kraj, nr_nabywcy in conn.execute(
        "SELECT c.kraj, c.nr_vat_nabywcy FROM rejestr_vat_call_off_zdarzenie z "
        "JOIN rejestr_vat_call_off c ON c.id = z.call_off_id "
        "WHERE z.rodzaj = 'powrot' AND substr(z.data, 1, 7) = ? AND z.anulowany_powod IS NULL AND c.anulowany_powod IS NULL ORDER BY z.id",
        (okres,),
    ).fetchall():
        _ustaw_obecnosc(sumy, (GRUPA_CALL_OFF, prefiks_vat_ue(kraj), nr_nabywcy[2:], FLAGA_CO_POWROT))

    ostrzezenia: list[str] = [*wykluczone, *pominiete]
    pozycje: dict[Klucz, int] = {}
    for klucz in sorted(sumy, key=klucz_sortowania):
        suma = sumy[klucz]
        if suma < 0:
            raise VatUeError(
                f"Suma pozycji {klucz[0]} dla kontrahenta {klucz[1]} {klucz[2]} za {okres} "
                f"wynosi {suma} zł, czyli jest ujemna. Informacja VAT-UE nie niesie ujemnej pozycji. Sprawdź korekty tego "
                "kontrahenta: zmniejszają więcej, niż wykazano. "
                "Informacja za ten miesiąc nie powstanie.",
                kod="vat_ue.ujemna_pozycja",
            )
        kwota_zl = zaokr_do_zlotych(suma)
        if kwota_zl == 0:
            ostrzezenia.append(
                f"Pozycja {klucz[0]} {klucz[1]} {klucz[2]} za {okres} ma sumę {suma} zł "
                "i po zaokrągleniu do pełnych złotych daje 0: nie wchodzi do informacji. "
                "Sprawdź, czy kwota jest właściwa."
            )
            continue
        pozycje[klucz] = kwota_zl
    return StanInformacji(
        okres=okres, pozycje=pozycje, ostrzezenia=tuple(ostrzezenia), wykluczone=tuple(wykluczone)
    )


def _korzen(conn: sqlite3.Connection, faktura_id: int) -> tuple[int, str]:
    """Id faktury pierwotnej, do której prowadzi łańcuch `koryguje_fakture_id` od `faktura_id`, i okres jej
    wiersza rejestru (korekta korekty dochodzi do korzenia)."""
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
    return biezaca, rejestr[0]


def _dodaj(sumy: dict[Klucz, Decimal], klucz: Klucz, kwota: Decimal) -> None:
    sumy[klucz] = sumy.get(klucz, Decimal("0")) + kwota


def _ustaw_obecnosc(sumy: dict[Klucz, Decimal], klucz: Klucz) -> None:
    """Pozycja call-off nie ma kwoty w XML, tylko obecność. Kolejna wysyłka albo powrót tego samego
    nabywcy w okresie zostaje wartością 1, a nie sumą, bo inaczej zmiana liczby wysyłek wyglądałaby na korektę."""
    sumy[klucz] = Decimal(1)
