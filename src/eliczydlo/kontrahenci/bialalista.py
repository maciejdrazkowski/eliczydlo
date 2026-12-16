"""Biała lista podatników VAT (`wykazpodatnikowvat.mf.gov.pl`).

API jest otwarte, bez uwierzytelnienia (zweryfikowane realnym
zapytaniem — patrz testy tego modułu).
Zasada nadrzędna: **weryfikacja ma ostrzegać,
nie blokować** — kontrahent zwolniony z VAT, niezarejestrowany albo
niezweryfikowany (błąd sieci) to informacja dla wystawiającego, nigdy
twardy stop. WŚRÓD sprawdzeń kontrahenta wykonywanych przed
wystawieniem faktury (biała lista, zwolnienie z VAT, rejestracja)
jedynym twardym stopem jest `core.stop_9a` (art. 9a ust. 3) — ten
moduł nim nie jest i nim nie będzie. To NIE znaczy, że `stop_9a` jest
jedynym twardym stopem w całym module `faktury` — ten ma niezależnie od
weryfikacji kontrahenta własne twarde stopy niezwiązane z tym tematem
(duplikat wystawianej faktury, brak domyślnego rachunku bankowego,
nierozstrzygnięty otwarty szkic KSeF, odrzucenie faktury — patrz
`raise` w `faktury/wystaw.py`). Zdanie wyżej mówi wyłącznie o
weryfikacji kontrahenta, nie o module `faktury` jako całości.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import httpx

from eliczydlo.core.kwoty import formatuj_kwote

_BASE_URL = "https://wykazpodatnikowvat.mf.gov.pl/api/search/nip"
_BASE_URL_RACHUNEK = "https://wykazpodatnikowvat.mf.gov.pl/api/check/nip"
_HTTP_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class WynikWeryfikacji:
    nip: str
    data_sprawdzenia: date
    znaleziony: bool
    status_vat: str | None  # np. "Czynny", "Zwolniony", "Niezarejestrowany", None gdy błąd
    nazwa: str | None
    adres: str | None
    rachunki: tuple[str, ...]
    blad: str | None = None  # ustawiony wyłącznie przy błędzie zapytania (sieć, 5xx, JSON)
    #: Identyfikator zapytania zwrócony przez API Ministerstwa
    #: Finansów. To NIE jest dana techniczna do logów: przy zapłacie
    #: powyżej 15 000 zł jest dowodem sprawdzenia rachunku w wykazie, czyli
    #: tym, co chroni koszt przed wykluczeniem z KPiR. Bez zapisanego
    #: `request_id` sprawdzenie formalnie się nie odbyło.
    request_id: str | None = None
    request_datetime: str | None = None

    @property
    def ostrzezenia(self) -> list[str]:
        """Lista komunikatów ostrzegawczych do wypisania wystawiającemu
        — NIGDY nie blokuje wystawienia faktury, tylko informuje."""
        if self.blad:
            return [
                f"Nie udało się zweryfikować NIP {self.nip} na białej liście: {self.blad}. "
                "Wystawienie faktury jest MOŻLIWE, ale bez potwierdzenia statusu kontrahenta."
            ]
        if not self.znaleziony:
            return [f"NIP {self.nip} nie znaleziony na białej liście (brak podmiotu)."]
        ostrzezenia = []
        if self.status_vat not in ("Czynny",):
            ostrzezenia.append(
                f"Kontrahent NIP {self.nip} ma status VAT '{self.status_vat}' "
                "(nie 'Czynny') na dzień sprawdzenia."
            )
        return ostrzezenia


def sprawdz(
    nip: str,
    na_dzien: date,
    client: httpx.Client | None = None,
) -> WynikWeryfikacji:
    """Sprawdza kontrahenta na białej liście VAT na dany dzień (
    zadanie: weryfikacja "na dzień wystawienia"). Nigdy nie rzuca
    wyjątku z powodu błędu sieci/API — zwraca wynik z `blad` ustawionym,
    żeby wywołujący (CLI) mógł zdecydować, jak ostrzec i kontynuować."""
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = http.get(f"{_BASE_URL}/{nip}", params={"date": na_dzien.isoformat()})
        r.raise_for_status()
        dane = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        return WynikWeryfikacji(
            nip=nip,
            data_sprawdzenia=na_dzien,
            znaleziony=False,
            status_vat=None,
            nazwa=None,
            adres=None,
            rachunki=(),
            blad=str(exc),
        )
    finally:
        if wlasny_klient:
            http.close()

    wynik_api = dane.get("result", {})
    request_id = wynik_api.get("requestId")
    request_datetime = wynik_api.get("requestDateTime")
    podmiot = wynik_api.get("subject")
    if podmiot is None:
        return WynikWeryfikacji(
            nip=nip,
            data_sprawdzenia=na_dzien,
            znaleziony=False,
            status_vat=None,
            nazwa=None,
            adres=None,
            rachunki=(),
            request_id=request_id,
            request_datetime=request_datetime,
        )

    return WynikWeryfikacji(
        nip=nip,
        data_sprawdzenia=na_dzien,
        znaleziony=True,
        status_vat=podmiot.get("statusVat"),
        nazwa=podmiot.get("name"),
        adres=podmiot.get("workingAddress") or podmiot.get("residenceAddress"),
        rachunki=tuple(podmiot.get("accountNumbers") or ()),
        request_id=request_id,
        request_datetime=request_datetime,
    )


#: Próg z art. 22p ust. 1 ustawy o PIT i art. 19 Prawa przedsiębiorców:
#: płatność za jednorazową transakcję o wartości PRZEKRACZAJĄCĄ 15 000 zł
#: (dokładnie 15 000 zł progu nie przekracza) musi iść na rachunek z
#: wykazu MF, inaczej koszt WYPADA z kosztów uzyskania przychodu. Nie
#: jest to kara umowna ani ryzyko — to podatek do dopłaty, liczony od
#: pełnej kwoty faktury.
PROG_WERYFIKACJI_RACHUNKU = Decimal("15000")

#: Pierwszy dzień nowego brzmienia art. 22p ustawy o PIT i art. 15d ustawy
#: o CIT. Stała, a nie wpis rejestru reguł: DU/2026/1371 art. 3 ust. 2 wskazuje
#: jednorazową granicę dla faktur, a nie kwotę ani stawkę wracającą co rok.
#: Do płatności z faktury wystawionej przed tą datą stosuje się brzmienie
#: dotychczasowe. Nowe brzmienie art. 22p i art. 15d obowiązuje od 1.01.2027
#: (art. 6 ustawy zmieniającej).
DZIEN_NOWEGO_BRZMIENIA_22P = date(2027, 1, 1)

#: Termin na zawiadomienie ZAW-NR liczony od dnia zlecenia przelewu
#: (art. 22p ust. 4 pkt 1 ustawy o PIT, art. 117ba § 3 pkt 2 Ordynacji).
DNI_NA_ZAW_NR = 7

#: Skutek zapłaty na rachunek spoza wykazu. Jeden tekst dla kontroli przed
#: przelewem i dla komunikatu o rachunku, żeby oba mówiły to samo.
ZDANIE_SKUTKU_SPOZA_WYKAZU = (
    "SKUTEK zapłaty powyżej 15 000 zł na ten rachunek: odpowiedzialność "
    "solidarna za podatek dostawcy (art. 117ba § 1 Ordynacji podatkowej). "
    "Dla faktury wystawionej przed 1.01.2027 zapłata wyklucza też koszt "
    "(art. 22p ust. 1 ustawy o PIT, art. 15d ustawy o CIT); kwotę "
    "kosztu podaje komunikat kosztu dla faktury."
)


@dataclass(frozen=True)
class WynikRachunku:
    """Odpowiedź MF na pytanie „czy TEN rachunek należy do TEGO NIP-u"."""

    nip: str
    rachunek: str
    data_sprawdzenia: date
    #: `True` — rachunek w wykazie; `False` — nie ma go tam; `None` —
    #: nie udało się zapytać (wtedy `blad` jest ustawiony). Trzeci stan
    #: istnieje po to, żeby awarii sieci nie dało się pomylić z
    #: odpowiedzią odmowną: pierwsze wymaga ponowienia, drugie — ZAW-NR.
    przypisany: bool | None
    request_id: str | None = None
    request_datetime: str | None = None
    blad: str | None = None

    @property
    def wolno_placic(self) -> bool:
        """Czy zapłata powyżej 15 000 zł na ten rachunek jest bezpieczna
        podatkowo. Niepewność (`None`) liczy się jako NIE — bo skutkiem
        pomyłki jest wykluczenie kosztu, a nie ostrzeżenie."""
        return self.przypisany is True

    @property
    def komunikat(self) -> str:
        if self.blad:
            return (
                f"NIE UDAŁO SIĘ sprawdzić rachunku {self.rachunek} dla NIP "
                f"{self.nip} w wykazie MF: {self.blad}\n"
                "Zapłata powyżej 15 000 zł BEZ sprawdzenia grozi odpowiedzialnością "
                "solidarną (art. 117ba § 1 Ordynacji podatkowej), a dla faktury "
                "sprzed 1.01.2027 także brakiem kosztu (art. 22p ust. 1 ustawy o PIT). "
                "Ponów sprawdzenie przed zleceniem przelewu."
            )
        if self.przypisany:
            return (
                f"Rachunek {self.rachunek} figuruje w wykazie MF dla NIP "
                f"{self.nip} na dzień {self.data_sprawdzenia.isoformat()}.\n"
                f"Identyfikator zapytania (dowód sprawdzenia): {self.request_id}"
            )
        return (
            f"Rachunek {self.rachunek} NIE figuruje w wykazie MF dla NIP "
            f"{self.nip} na dzień {self.data_sprawdzenia.isoformat()}.\n"
            f"{ZDANIE_SKUTKU_SPOZA_WYKAZU}\n"
            "CO ZROBIĆ — jedno z dwóch:\n"
            "  1. Zapłacić na rachunek, który JEST w wykazie (poproś "
            "kontrahenta o właściwy numer), albo\n"
            "  2. zapłacić na ten rachunek i złożyć zawiadomienie ZAW-NR "
            "(art. 117ba § 3 pkt 2 Ordynacji podatkowej) w ciągu 7 dni "
            "od dnia zlecenia przelewu — przy pierwszej "
            "zapłacie na ten rachunek — do naczelnika urzędu "
            "skarbowego właściwego dla podatnika, który dokonał "
            "zapłaty należności (nabywcy, nie wystawcy faktury). "
            "Zawiadomienie przywraca koszt (faktura sprzed 1.01.2027) i zdejmuje "
            "odpowiedzialność solidarną.\n"
            f"Identyfikator zapytania (dowód sprawdzenia): {self.request_id}"
        )


def sprawdz_rachunek(
    nip: str,
    rachunek: str,
    na_dzien: date,
    client: httpx.Client | None = None,
) -> WynikRachunku:
    """Pyta wykaz MF, czy rachunek jest przypisany do NIP-u na dany dzień
.

    To jest INNE pytanie niż `sprawdz`. Tamto sprawdza status VAT
    kontrahenta na dzień wystawienia faktury i ma tylko ostrzegać.
    To sprawdza rachunek na dzień ZLECENIA PRZELEWU i ma realny skutek
    podatkowy — dlatego zapisywany jest `request_id`, bez którego
    sprawdzenie formalnie się nie odbyło.

    Numer rachunku jest normalizowany do samych cyfr: wykaz przyjmuje
    NRB bez spacji i bez przedrostka `PL`, a człowiek przepisuje numer
    tak, jak go widzi na fakturze."""
    numer = "".join(z for z in rachunek if z.isdigit())
    wlasny_klient = client is None
    http = client or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        r = http.get(
            f"{_BASE_URL_RACHUNEK}/{nip}/bank-account/{numer}",
            params={"date": na_dzien.isoformat()},
        )
        r.raise_for_status()
        dane = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        return WynikRachunku(
            nip=nip,
            rachunek=rachunek,
            data_sprawdzenia=na_dzien,
            przypisany=None,
            blad=str(exc),
        )
    finally:
        if wlasny_klient:
            http.close()

    wynik_api = dane.get("result", {})
    przypisany_tekst = (wynik_api.get("accountAssigned") or "").upper()
    return WynikRachunku(
        nip=nip,
        rachunek=rachunek,
        data_sprawdzenia=na_dzien,
        # Wprost porównanie z "TAK": każda inna odpowiedź, także
        # nieznana, ma znaczyć „nie wolno płacić bez ZAW-NR". Domyślne
        # `True` na nierozpoznanej wartości byłoby błędem kosztującym
        # podatek.
        przypisany=przypisany_tekst == "TAK",
        request_id=wynik_api.get("requestId"),
        request_datetime=wynik_api.get("requestDateTime"),
    )


@dataclass(frozen=True)
class Platnosc:
    """Jedna zapłata części faktury zakupu i to, co o niej wiadomo."""

    data: date
    #: Dodatnia.
    kwota: Decimal
    #: `True`: zapłata bez pośrednictwa rachunku płatniczego (gotówka).
    bez_rachunku: bool = False
    #: `True`: rachunek odbiorcy był w wykazie MF na dzień zlecenia
    #: przelewu (pozytywne sprawdzenie tego dnia). Bez takiego sprawdzenia
    #: rachunek traktujemy jak spoza wykazu: brak wiedzy nie jest zgodą.
    w_wykazie: bool = False
    #: Najwcześniejsza data ZAW-NR złożona dla tego rachunku po zapłacie,
    #: `None` gdy nie ma zawiadomienia.
    zaw_nr: date | None = None


@dataclass(frozen=True)
class KomunikatKosztu:
    #: Wyłączenia z kosztów (albo zwiększenia przychodów) po miesiącu
    #: płatności: (rok, miesiąc, kwota).
    wylaczenia: tuple[tuple[int, int, Decimal], ...]
    #: Zapłaty na rachunek spoza wykazu bez ZAW-NR; odpowiedzialność solidarna.
    ostrzezenia: tuple[str, ...]
    tekst: str


def komunikat_kosztu(
    *,
    brutto: Decimal,
    data_wystawienia: date,
    platnosci: Sequence[Platnosc],
) -> KomunikatKosztu:
    """Ocena kosztu zapłat jednej faktury zakupu według przepisu, który
    obowiązuje dla daty wystawienia (art. 3 ust. 2 DU/2026/1371).

    Transakcja nie przekraczająca 15 000 zł nie podlega art. 22p ani
    art. 117ba, więc nie ma w niej wyłączeń ani ostrzeżeń.

    Zapłata bez rachunku płatniczego wyłącza koszt w tej części zawsze
    (art. 22p ust. 1 pkt 1 PIT w brzmieniu do 31.12.2026 i ust. 1 od
    1.01.2027). Zapłata na rachunek spoza wykazu wyłącza koszt tylko dla
    faktury sprzed 1.01.2027, i tylko bez ZAW-NR złożonego w ciągu 7 dni
    od zlecenia przelewu. Od 1.01.2027 taka zapłata jedynie rodzi
    odpowiedzialność solidarną (art. 117ba OP), więc dostaje ostrzeżenie.

    Wyłączenie liczy się w miesiącu płatności. Komunikat nie ocenia
    płatności MPP (art. 22p ust. 1 pkt 3 w brzmieniu do 31.12.2026); to
    osobna kontrola przelewu."""
    if brutto <= PROG_WERYFIKACJI_RACHUNKU:
        return KomunikatKosztu(
            wylaczenia=(),
            ostrzezenia=(),
            tekst=(
                "Transakcja nie przekracza 15 000 zł: art. 22p ust. 1 ustawy o PIT "
                "i art. 15d ust. 1 ustawy o CIT nie mają zastosowania."
            ),
        )

    przed_zmiana = data_wystawienia < DZIEN_NOWEGO_BRZMIENIA_22P
    wylaczone: dict[tuple[int, int], Decimal] = {}
    ostrzezenia: list[str] = []
    for p in platnosci:
        if p.bez_rachunku:
            wylaczone[(p.data.year, p.data.month)] = (
                wylaczone.get((p.data.year, p.data.month), Decimal(0)) + p.kwota
            )
            continue
        zaw_nr_w_terminie = (
            p.zaw_nr is not None and 0 <= (p.zaw_nr - p.data).days <= DNI_NA_ZAW_NR
        )
        if p.w_wykazie:
            continue
        if not zaw_nr_w_terminie:
            ostrzezenia.append(
                f"Zapłata {formatuj_kwote(p.kwota)} zł z {p.data.isoformat()} na "
                "rachunek spoza wykazu MF bez ZAW-NR w ciągu 7 dni od zlecenia "
                "przelewu: odpowiedzialność solidarna za podatek dostawcy "
                "(art. 117ba § 1 Ordynacji podatkowej)."
            )
        if przed_zmiana and not zaw_nr_w_terminie:
            wylaczone[(p.data.year, p.data.month)] = (
                wylaczone.get((p.data.year, p.data.month), Decimal(0)) + p.kwota
            )

    wylaczenia = tuple(
        (rok, miesiac, kwota) for (rok, miesiac), kwota in sorted(wylaczone.items())
    )

    if przed_zmiana:
        zasada = (
            "Faktura wystawiona przed 1.01.2027: stosuje się art. 22p ust. 1 "
            "pkt 1 i 2 ustawy o PIT w brzmieniu do 31.12.2026 (art. 3 ust. 2 "
            "DU/2026/1371)."
        )
    else:
        zasada = (
            "Faktura wystawiona od 1.01.2027: koszt wyłącza się tylko przy "
            "zapłacie bez rachunku płatniczego (art. 22p ust. 1 ustawy o PIT, "
            "art. 15d ust. 1 ustawy o CIT)."
        )
    linie = [zasada]
    if wylaczenia:
        for rok, miesiac, kwota in wylaczenia:
            linie.append(
                f"Zmniejsz koszty w miesiącu {miesiac:02d}.{rok} o "
                f"{formatuj_kwote(kwota)} zł, a gdy nie ma czego zmniejszyć, "
                "zwiększ przychody (art. 22p ust. 2 ustawy o PIT, art. 15d ust. 2 "
                "ustawy o CIT)."
            )
    else:
        linie.append("Koszt nie wymaga korekty z tych zapłat.")
    linie.extend(ostrzezenia)
    return KomunikatKosztu(
        wylaczenia=wylaczenia,
        ostrzezenia=tuple(ostrzezenia),
        tekst="\n".join(linie),
    )
