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
from decimal import ROUND_HALF_UP, Decimal

import httpx

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import rejestr_regul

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
            "Zapłata w mechanizmie podzielonej płatności (MPP) tego skutku nie ma: art. 22p ust. 4 pkt 3 "
            "ustawy o PIT, art. 117ba § 3 pkt 4 Ordynacji podatkowej.\n"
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
    #: ZAW-NR obowiązujący dla tej zapłaty: złożony w terminie przy pierwszej zapłacie na ten rachunek
    #: (ustala go warstwa usług, `uslugi.kontrahenci`), `None` gdy go nie ma albo nie jest w terminie.
    zaw_nr: date | None = None
    #: Czy dostawca był w dniu zapłaty czynnym podatnikiem VAT. Tylko wtedy rachunek spoza wykazu ma skutek
    #: (art. 22p ust. 1 pkt 2 ustawy o PIT, art. 117ba § 1 OP). `False` także dla dostawcy zagranicznego i dostaw
    #: rozliczanych przez nabywcę; `None`, gdy program tego nie wie.
    dostawca_czynny: bool | None = None
    #: Zapłata w mechanizmie podzielonej płatności. Przelew spoza wykazu w MPP nie wyłącza kosztu
    #: (art. 22p ust. 4 pkt 3 PIT). Brak znacznika w wyciągu to `False`, jak dotąd.
    zaplata_mpp: bool = False
    #: Dzień zlecenia przelewu nieznany (albo rachunek ma taki dzień w innej zapłacie): nie wiadomo, czy rachunek był
    #: w wykazie i czy termin ZAW-NR został dotrzymany. Taka zapłata nie wyklucza kosztu i nie rodzi ostrzeżenia;
    #: komunikat mówi tylko, że dzień trzeba podać. Pole `data` jest wtedy bez znaczenia.
    dzien_nieznany: bool = False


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


def _udzial_kosztu(kwota: Decimal, koszt: Decimal, brutto: Decimal) -> Decimal:
    """Część kosztu w KPiR przypadająca na zapłatę: kwota razy koszt/brutto. Zapłata bez rachunku albo na rachunek
    spoza wykazu wyłącza koszt tylko w tej części (art. 22p ust. 1 PIT), a VAT nieodliczony wchodzi do kosztu,
    odliczony nie."""
    return (kwota * koszt / brutto).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def komunikat_kosztu(
    *,
    brutto: Decimal | None,
    koszt: Decimal | None,
    data_wystawienia: date,
    platnosci: Sequence[Platnosc],
    srodek_trwaly: bool = False,
) -> KomunikatKosztu:
    """Ocena kosztu zapłat jednej faktury zakupu według przepisu, który
    obowiązuje dla daty wystawienia (art. 3 ust. 2 DU/2026/1371).

    `brutto` (złote) decyduje o progu 15 000 zł. `koszt` (złote) to część faktury, która wchodzi do KPiR: netto
    plus VAT nieodliczony. Wyłączenia i nieustalone liczą się z tej części, proporcjonalnie do zapłaty. `None`
    oznacza, że program nie wie, jaki to koszt, więc nie podaje kwot.

    Transakcja nie przekraczająca 15 000 zł nie podlega art. 22p ani
    art. 117ba, więc nie ma w niej wyłączeń ani ostrzeżeń.

    Zapłata bez rachunku płatniczego wyłącza koszt w tej części zawsze
    (art. 22p ust. 1 pkt 1 PIT w brzmieniu do 31.12.2026 i ust. 1 od
    1.01.2027). Zapłata na rachunek spoza wykazu wyłącza koszt tylko dla
    faktury sprzed 1.01.2027, i tylko bez ZAW-NR złożonego w ciągu 7 dni
    od zlecenia przelewu, i tylko gdy dostawca był czynnym podatnikiem VAT. Od 1.01.2027 taka zapłata jedynie rodzi
    odpowiedzialność solidarną (art. 117ba OP), więc dostaje ostrzeżenie.

    Wyłączenie liczy się w miesiącu płatności. Płatność oznaczona jako MPP nie wyłącza kosztu
    jako przelew spoza wykazu (art. 22p ust. 4 pkt 3 PIT). Komunikat nie ocenia zapłaty poza MPP
    (art. 22p ust. 1 pkt 3 w brzmieniu do 31.12.2026); to osobna kontrola przelewu."""
    if brutto is None:
        # Faktura w walucie obcej bez kursu NBP: bez brutto w złotych nie wiadomo, czy próg jest przekroczony,
        # więc program nie podaje żadnej kwoty kosztu ani ostrzeżenia.
        return KomunikatKosztu(
            wylaczenia=(),
            nieustalone=(),
            ostrzezenia=(),
            tekst=(
                "Faktura w walucie obcej bez kursu NBP: nie wiadomo, czy transakcja przekracza 15 000 zł, "
                "więc nie podaję kwoty kosztu. Uzupełnij kurs faktury (kurs uzupelnij) i sprawdź komunikat ponownie."
            ),
        )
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
    # Bez kwoty kosztu nie ma wyłączenia, ale ostrzeżenie z art. 117ba OP zależy od zapłaty, nie od kosztu.
    przed_zmiana = (
        rejestr_regul.wartosc(
            rejestr_regul.BIALA_LISTA_ZAPLATA_SPOZA_WYKAZU_WYKLUCZA_KOSZT, data_wystawienia
        )
        == 1
    )
    wylaczone: dict[tuple[int, int], Decimal] = {}
    nieustalone: dict[tuple[int, int], Decimal] = {}
    bez_skutku = Decimal(0)
    ostrzezenia: list[str] = []
    bez_dnia = Decimal(0)
    for p in platnosci:
        if p.bez_rachunku:
            if koszt is not None:
                wylaczone[(p.data.year, p.data.month)] = wylaczone.get((p.data.year, p.data.month), Decimal(0)) + (
                    _udzial_kosztu(p.kwota, koszt, brutto)
                )
            continue
        # Dostawca nieczynny i MPP nie mają skutku niezależnie od rachunku, więc rozstrzyga się je przed brakiem dnia
        # zlecenia: wtedy nie ma czego pytać o wykaz.
        if p.dostawca_czynny is False:
            bez_skutku += p.kwota
            continue
        if p.zaplata_mpp:
            # Podzielona płatność nie ma skutku ani w kosztach, ani w odpowiedzialności solidarnej
            # (art. 22p ust. 4 pkt 3 PIT, art. 117ba § 3 pkt 4 OP), więc ani wyłączenia, ani ostrzeżenia.
            continue
        if p.dzien_nieznany:
            bez_dnia += p.kwota
            continue
        if p.w_wykazie:
            continue
        if p.zaw_nr is None:
            warunek = (
                ""
                if p.dostawca_czynny
                else "Jeżeli dostawca był tego dnia czynnym podatnikiem VAT (sprawdź go w wykazie na ten dzień): "
            )
            dni_zaw = int(rejestr_regul.wartosc(rejestr_regul.BIALA_LISTA_DNI_ZAW_NR, p.data))
            ostrzezenia.append(
                f"{warunek}Zapłata {formatuj_kwote(p.kwota)} zł z {p.data.isoformat()} na "
                f"rachunek spoza wykazu MF bez ZAW-NR w ciągu {dni_zaw} dni od zlecenia "
                "przelewu: odpowiedzialność solidarna za podatek dostawcy "
                "(art. 117ba § 1 Ordynacji podatkowej)."
            )
            if przed_zmiana and koszt is not None:
                zbior = wylaczone if p.dostawca_czynny else nieustalone
                zbior[(p.data.year, p.data.month)] = zbior.get((p.data.year, p.data.month), Decimal(0)) + (
                    _udzial_kosztu(p.kwota, koszt, brutto)
                )

    wylaczenia = tuple(
        (rok, miesiac, kwota) for (rok, miesiac), kwota in sorted(wylaczone.items())
    )
    do_ustalenia = tuple(
        (rok, miesiac, kwota) for (rok, miesiac), kwota in sorted(nieustalone.items())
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
    if koszt is None:
        # Bez kwoty kosztu program nie podaje wyłączenia, a źródłem zdania jest to, czego brakuje.
        linie.append(
            "Środek trwały: koszt wchodzi do KPiR przez odpisy amortyzacyjne, których program tu nie liczy, więc kwoty "
            "wyłączenia nie podaję. Ostrzeżenia z art. 117ba OP poniżej obowiązują niezależnie od kosztu."
            if srodek_trwaly
            else "Nie wiadomo, jaka część faktury wchodzi do kosztów: brak wpisu w rejestrze VAT z prawem do odliczenia. "
            "Zaksięguj zakup w rejestrze VAT i sprawdź komunikat ponownie; kwoty kosztu nie podaję. "
            "Ostrzeżenia z art. 117ba OP poniżej obowiązują niezależnie od kosztu."
        )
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
            "program nie zna statusu VAT dostawcy z dnia zapłaty. Sprawdź dostawcę w wykazie na ten dzień. "
            "Zmniejszenie dotyczy tylko czynnego podatnika VAT (art. 22p ust. 1 pkt 2 ustawy o PIT, "
            "art. 15d ust. 1 pkt 2 ustawy o CIT)."
        )
    if bez_dnia:
        linie.append(
            f"Nie ustalono, czy zapłata {formatuj_kwote(bez_dnia)} zł wyklucza koszt: "
            "nie podano dnia zlecenia przelewu (wykaz i termin ZAW-NR liczy się od tego dnia). Podaj dzień zlecenia "
            "i sprawdź komunikat ponownie; do tego czasu program nie orzeka."
        )
    if bez_skutku:
        linie.append(
            f"Zapłata {formatuj_kwote(bez_skutku)} zł nie zmienia kosztu: dostawca nie jest "
            "czynnym podatnikiem VAT albo podatek rozlicza nabywca."
        )
    if koszt is not None and not wylaczenia and not do_ustalenia and not bez_dnia:
        linie.append("Koszt nie wymaga korekty z tych zapłat.")
    linie.extend(ostrzezenia)
    return KomunikatKosztu(
        wylaczenia=wylaczenia,
        nieustalone=do_ustalenia,
        ostrzezenia=tuple(ostrzezenia),
        tekst="\n".join(linie),
    )
