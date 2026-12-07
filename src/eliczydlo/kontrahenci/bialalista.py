"""Biała lista podatników VAT (`wl-api.mf.gov.pl`).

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

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import httpx

_BASE_URL = "https://wl-api.mf.gov.pl/api/search/nip"
_BASE_URL_RACHUNEK = "https://wl-api.mf.gov.pl/api/check/nip"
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
                "Zapłata powyżej 15 000 zł BEZ sprawdzenia wyklucza koszt z KPiR "
                "(art. 22p ust. 1 ustawy o PIT). Ponów sprawdzenie przed "
                "zleceniem przelewu."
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
            "SKUTEK zapłaty powyżej 15 000 zł na ten rachunek: koszt wypada z KPiR "
            "(art. 22p ust. 1 ustawy o PIT), a przy transakcji z VAT dochodzi "
            "odpowiedzialność solidarna za podatek dostawcy (art. 117ba § 1 "
            "Ordynacji podatkowej).\n"
            "CO ZROBIĆ — jedno z dwóch:\n"
            "  1. Zapłacić na rachunek, który JEST w wykazie (poproś "
            "kontrahenta o właściwy numer), albo\n"
            "  2. zapłacić na ten rachunek i złożyć zawiadomienie ZAW-NR "
            "(art. 117ba § 3 pkt 2 Ordynacji podatkowej) w ciągu 7 dni "
            "od dnia zlecenia przelewu — przy pierwszej "
            "zapłacie na ten rachunek — do naczelnika urzędu "
            "skarbowego właściwego dla podatnika, który dokonał "
            "zapłaty należności (nabywcy, nie wystawcy faktury). "
            "Zawiadomienie przywraca koszt i zdejmuje odpowiedzialność "
            "solidarną.\n"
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
