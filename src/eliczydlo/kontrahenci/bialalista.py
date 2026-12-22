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
from datetime import date, timedelta
from decimal import Decimal

import httpx

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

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


#: Próg transakcji, termin ZAW-NR i skutek płatności spoza wykazu są w rejestrze reguł.
#: Próg 15 000 zł jest w art. 19 pkt 2 Prawa przedsiębiorców, a art. 22p PIT i art. 15d CIT
#: wiążą z nim skutek kosztowy. Brzmienie art. 22p i art. 15d od 1.01.2027 zmienia DU/2026/1371
#: (art. 3 ust. 2): do płatności z faktury wystawionej wcześniej stosuje się dawne brzmienie.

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
            "CO ZROBIĆ — jedno z trzech:\n"
            "  1. Zapłacić na rachunek, który JEST w wykazie (poproś "
            "kontrahenta o właściwy numer), albo\n"
            "  2. zapłacić przelewem z mechanizmem podzielonej płatności (MPP): wtedy "
            "przepisy o rachunku spoza wykazu się nie stosują (art. 22p ust. 4 pkt 3 ustawy o PIT, "
            "art. 117ba § 3 pkt 4 Ordynacji podatkowej), albo\n"
            "  3. zapłacić na ten rachunek i złożyć zawiadomienie ZAW-NR "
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
    #: Dodatnia; `None`, gdy program nie zna kwoty tej zapłaty w złotych (`powod_nieustalenia` mówi dlaczego).
    #: Taka zapłata nie wchodzi do wyłączeń ani ostrzeżeń, a pozostałe zapłaty tej faktury oceniają się dalej.
    kwota: Decimal | None
    #: `True`: zapłata bez pośrednictwa rachunku płatniczego (gotówka).
    bez_rachunku: bool = False
    #: `True`: rachunek odbiorcy był w wykazie MF na dzień zlecenia
    #: przelewu (pozytywne sprawdzenie tego dnia). Bez takiego sprawdzenia
    #: rachunek traktujemy jak spoza wykazu: brak wiedzy nie jest zgodą.
    w_wykazie: bool = False
    #: Najwcześniejsza data ZAW-NR złożona dla tego rachunku po dacie zlecenia przelewu,
    #: `None` gdy nie ma zawiadomienia.
    zaw_nr: date | None = None
    #: Czy dostawca był w dniu zapłaty czynnym podatnikiem VAT. Tylko wtedy rachunek spoza wykazu ma skutek
    #: (art. 22p ust. 1 pkt 2 ustawy o PIT, art. 117ba § 1 OP). `False` także dla dostawcy zagranicznego i dostaw
    #: rozliczanych przez nabywcę; `None`, gdy program tego nie wie.
    dostawca_czynny: bool | None = None
    #: `True`: zapłata przelewem z mechanizmem podzielonej płatności (art. 108a). Ustawa wtedy nie stosuje
    #: przepisów o rachunku spoza wykazu: nie wyłącza kosztu i nie rodzi ostrzeżenia (art. 22p ust. 4 pkt 3
    #: PIT, art. 117ba § 3 pkt 4 OP). Brak znacznika w wyciągu to `False`.
    zaplata_mpp: bool = False
    #: `True`: zawiadomienie ZAW-NR na ten rachunek złożono w terminie przy PIERWSZEJ zapłacie na ten rachunek,
    #: więc obejmuje też tę zapłatę (art. 117ba § 3 pkt 2 OP, art. 22p ust. 4 pkt 1 PIT). Liczy to wołający,
    #: bo pierwsza zapłata może leżeć poza tą fakturą.
    objety_zawiadomieniem_pierwszej_zaplaty: bool = False
    #: Data zlecenia przelewu (`wyciag_pozycja.data_zlecenia`). Od niej biegnie 7-dniowy termin ZAW-NR (art. 117ba
    #: § 3 pkt 2 OP) i na nią ocenia się rachunek oraz status VAT dostawcy (art. 22p ust. 1 pkt 2 i ust. 4 pkt 1 PIT).
    #: `None`: nieznana, więc zapłata trafia do `bez_daty`; program nie zgaduje tej daty z daty waluty.
    zlecenie: date | None = None
    powod_nieustalenia: str = ""


@dataclass(frozen=True)
class KomunikatKosztu:
    #: Wyłączenia z kosztów (albo zwiększenia przychodów) po miesiącu
    #: płatności: (rok, miesiąc, kwota).
    wylaczenia: tuple[tuple[int, int, Decimal], ...]
    #: Zapłaty na rachunek spoza wykazu, przy których nie wiadomo, czy dostawca był czynnym podatnikiem VAT:
    #: (rok, miesiąc, kwota). Program nie każe wtedy zmniejszać kosztów, tylko sprawdzić dostawcę.
    nieustalone: tuple[tuple[int, int, Decimal], ...]
    #: Zapłaty na rachunek spoza wykazu bez ZAW-NR; odpowiedzialność solidarna.
    ostrzezenia: tuple[str, ...]
    tekst: str
    #: Zapłaty na rachunek spoza wykazu bez daty zlecenia przelewu: nie wiadomo, czy są wyłączeniem, czy
    #: ostrzeżeniem. (rok, miesiąc, kwota).
    bez_daty: tuple[tuple[int, int, Decimal], ...] = ()


def koniec_terminu_zaw(zlecenie: date) -> date:
    """Ostatni dzień terminu ZAW-NR liczonego od zlecenia przelewu: 7 dni kalendarzowych, bez dnia zlecenia
    (art. 117ba § 3 pkt 2 OP, art. 12 § 1 OP). Gdy wypada w sobotę, niedzielę albo święto, to następny dzień
    roboczy (art. 12 § 5 OP)."""
    dni = int(rejestr_regul.wartosc(rejestr_regul.BIALA_LISTA_DNI_ZAW_NR, zlecenie))
    return przesun_na_dzien_roboczy(zlecenie + timedelta(days=dni))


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
    od zlecenia przelewu, i tylko gdy dostawca był czynnym podatnikiem VAT. Od 1.01.2027 taka zapłata jedynie rodzi
    odpowiedzialność solidarną (art. 117ba OP), więc dostaje ostrzeżenie.

    Wyłączenie liczy się w miesiącu zlecenia przelewu (art. 22p ust. 2 PIT, art. 15d ust. 2 CIT), a dla zapłaty bez
    rachunku w miesiącu zapłaty. Komunikat nie ocenia
    rachunku spoza wykazu z płatnością MPP (`Platnosc.zaplata_mpp`): ustawa tych przepisów wtedy nie stosuje
    (art. 22p ust. 4 pkt 3 PIT). Sam warunek MPP jako odrębny koszt (art. 22p ust. 1 pkt 3 w brzmieniu
    do 31.12.2026) nie jest tu oceniany; to osobna kontrola przelewu."""
    prog = rejestr_regul.wartosc(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, data_wystawienia)
    if brutto <= prog:
        return KomunikatKosztu(
            wylaczenia=(),
            nieustalone=(),
            ostrzezenia=(),
            tekst=(
                "Transakcja nie przekracza 15 000 zł: art. 22p ust. 1 ustawy o PIT "
                "i art. 15d ust. 1 ustawy o CIT nie mają zastosowania."
            ),
        )

    przed_zmiana = (
        rejestr_regul.wartosc(
            rejestr_regul.BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT, data_wystawienia
        )
        == 1
    )
    wylaczone: dict[tuple[int, int], Decimal] = {}
    nieustalone: dict[tuple[int, int], Decimal] = {}
    bez_daty_zlecenia: dict[tuple[int, int], Decimal] = {}
    bez_skutku = Decimal(0)
    ostrzezenia: list[str] = []
    nieustalone_kwoty: list[Platnosc] = []
    for p in platnosci:
        if p.kwota is None:
            nieustalone_kwoty.append(p)
            continue
        if p.bez_rachunku:
            wylaczone[(p.data.year, p.data.month)] = (
                wylaczone.get((p.data.year, p.data.month), Decimal(0)) + p.kwota
            )
            continue
        if p.w_wykazie or p.zaplata_mpp:
            continue
        if p.dostawca_czynny is False:
            bez_skutku += p.kwota
            continue
        if p.zlecenie is None:
            bez_daty_zlecenia[(p.data.year, p.data.month)] = (
                bez_daty_zlecenia.get((p.data.year, p.data.month), Decimal(0)) + p.kwota
            )
            continue
        dni_zaw = int(rejestr_regul.wartosc(rejestr_regul.BIALA_LISTA_DNI_ZAW_NR, p.zlecenie))
        zaw_nr_w_terminie = p.objety_zawiadomieniem_pierwszej_zaplaty or (
            p.zaw_nr is not None and p.zlecenie <= p.zaw_nr <= koniec_terminu_zaw(p.zlecenie)
        )
        if not zaw_nr_w_terminie:
            warunek = (
                ""
                if p.dostawca_czynny
                else "Jeżeli dostawca był czynnym podatnikiem VAT w dniu zlecenia przelewu (sprawdź go w wykazie na ten dzień): "
            )
            ostrzezenia.append(
                f"{warunek}Zapłata {formatuj_kwote(p.kwota)} zł ze zlecenia z {p.zlecenie.isoformat()} na "
                f"rachunek spoza wykazu MF bez ZAW-NR w ciągu {dni_zaw} dni od zlecenia "
                "przelewu: odpowiedzialność solidarna za podatek dostawcy "
                "(art. 117ba § 1 Ordynacji podatkowej)."
            )
        if przed_zmiana and not zaw_nr_w_terminie:
            zbior = wylaczone if p.dostawca_czynny else nieustalone
            zbior[(p.zlecenie.year, p.zlecenie.month)] = (
                zbior.get((p.zlecenie.year, p.zlecenie.month), Decimal(0)) + p.kwota
            )

    wylaczenia = tuple(
        (rok, miesiac, kwota) for (rok, miesiac), kwota in sorted(wylaczone.items())
    )
    do_ustalenia = tuple(
        (rok, miesiac, kwota) for (rok, miesiac), kwota in sorted(nieustalone.items())
    )
    bez_daty = tuple(
        (rok, miesiac, kwota) for (rok, miesiac), kwota in sorted(bez_daty_zlecenia.items())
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
    for rok, miesiac, kwota in do_ustalenia:
        linie.append(
            f"Nie ustalono, czy zmniejszyć koszty w miesiącu {miesiac:02d}.{rok} o {formatuj_kwote(kwota)} zł: "
            "program nie zna statusu VAT dostawcy z dnia zlecenia przelewu. Sprawdź dostawcę w wykazie na ten dzień. "
            "Zmniejszenie dotyczy tylko czynnego podatnika VAT (art. 22p ust. 1 pkt 2 ustawy o PIT, "
            "art. 15d ust. 1 pkt 2 ustawy o CIT)."
        )
    for rok, miesiac, kwota in bez_daty:
        linie.append(
            f"Nie ustalono, czy zapłata {formatuj_kwote(kwota)} zł z miesiąca {miesiac:02d}.{rok} wpływa na koszt "
            "albo na odpowiedzialność solidarną: brak daty zlecenia przelewu, a od niej zależy wykaz i status VAT "
            "dostawcy. Podaj ją poleceniem `bank zlecenie --pozycja N --data RRRR-MM-DD` (okno i strona robią to samo)."
        )
    for p in nieustalone_kwoty:
        linie.append(f"Nie ustalono kosztu zapłaty z {p.data.isoformat()}: {p.powod_nieustalenia}")
    if bez_skutku:
        linie.append(
            f"Zapłata {formatuj_kwote(bez_skutku)} zł na rachunek spoza wykazu nie zmienia kosztu: dostawca nie jest "
            "czynnym podatnikiem VAT albo podatek rozlicza nabywca."
        )
    if not wylaczenia and not do_ustalenia and not bez_daty and not nieustalone_kwoty:
        linie.append("Koszt nie wymaga korekty z tych zapłat.")
    linie.extend(ostrzezenia)
    return KomunikatKosztu(
        wylaczenia=wylaczenia,
        nieustalone=do_ustalenia,
        ostrzezenia=tuple(ostrzezenia),
        tekst="\n".join(linie),
        bez_daty=bez_daty,
    )
