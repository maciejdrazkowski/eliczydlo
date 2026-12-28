"""Profil podatkowy — stan podatnika w czasie (ekran 21 kartotek,
migracja `0026_kartoteki_i_historie.sql`, tabela `profil_podatkowy`).

## To NIE jest silnik — ale silnik już go czyta, ostrożnie przeczytaj to zdanie

Sprawdzone: ten akapit i docstring `obowiazujacy` niżej
opisywały stan SPRZED — silnik dziś ten profil CZYTA, nie zgaduje.
`podatki/deklaracja.py::forma_na_dzien` (jedyne miejsce tamtego modułu
rozstrzygające formę, patrz jej docstring) woła `obowiazujacy` wprost,
a przez nią `wylicz_narastajaco`/`skladka_za_miesiac_wg_profilu` liczą
zaliczkę PIT i składkę zdrowotną MIESIĘCZNĄ wzorem właściwym zapisanej
formie — liniowym ALBO skali, nie zawsze liniowym. `podatki/
obliczenia.py` niesie formuły OBU form (dodał skalę obok liniowego)
i samo nie zakłada żadnej — wybiera ją wołający. `podatki/
pit36l_roczny.py` naprawdę liczy wyłącznie liniowca, ale to nie jest
zaniedbanie: to cały zakres tego modułu z definicji nazwy (odpowiednik
dla skali to `podatki/pit36_roczny.py`, osobny plik, od). `podatki/
skladka_roczna.py` sprawdza formę WPROST (`formy_wystepujace`) i
odmawia dla roku obejmującego cokolwiek poza liniowym, zamiast po cichu
założyć — to jest świadoma odmowa, nie zgadywanie.

Zostaje jedna rzecz NAPRAWDĘ nierozstrzygnięta, i to jest dziś jedyny
powód, dla którego ten moduł ostrzega ekran, który go czyta: zapisanie
profilu nie jest potwierdzeniem, że wybrana forma jest w ogóle
SKUTECZNIE wybrana („czy podatek liniowy jest w
ogóle skutecznie wybrany" — oznaczone jako blokujące twardo,
„nieustalone, nie wolno zakładać"; dokument w ręku: oświadczenie w
CEIDG). To jest — nie coś, co ten moduł, ani silnik,
który go dziś czyta, umie albo próbuje rozstrzygnąć.

Ten moduł zapisuje i odczytuje to, co podatnik ZADEKLAROWAŁ. Ekran
korzystający z niego MUSI mimo to pokazać zastrzeżenie wprost —
patrz `uslugi/podatki.py::OSTRZEZENIE_PROFIL_NIE_STERUJE_SILNIKIEM` (ta
sama kartoteka, ten sam ekran) — inaczej kartoteka „PIT skala
podatkowa" obok POPRAWNIE policzonej zaliczki skali wyglądałaby jak coś
więcej niż zapis deklaracji, którym naprawdę jest.

## Effective dating — ten sam rozjazd, który już raz wywrócił dwie funkcje

`obowiazuje_do IS NULL` w tabeli znaczy „obowiązuje nadal" — profil
NALEŻY do każdego dnia od `obowiazuje_od` w przód, nigdy „nie ten
okres". Każde porównanie z tą kolumną idzie przez
`COALESCE(obowiazuje_do, '9999-12-31')`, dokładnie jak w wyzwalaczach
nakładania (migracja 0026) i jak w `uslugi.rozliczenie._nalezy_do_okresu`.

## Blokady mieszkają w schemacie, nie tutaj

Nakładanie się okresów (`trg_profil_podatkowy_nakladanie_insert/_update`),
brak dwóch profili zaczynających się tego samego dnia
(`uq_profil_podatkowy_od`) i najwyżej jeden otwarty profil
(`uq_profil_podatkowy_otwarty`) pilnuje baza. Ten moduł ich NIE powiela w
Pythonie — łapie `sqlite3.IntegrityError` z sygnaturą wyzwalacza i
zamienia na czytelny wyjątek domenowy, tak samo jak `ksef.proba
.otworz_probe` robi to dla `uq_proba_wysylki_ksef_otwarta`."""

from __future__ import annotations

from eliczydlo.bledy import KonfiguracjaError, NieprawidloweDaneError, PodatkiError
from collections.abc import Iterable, Sequence
import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, timedelta

from eliczydlo.core import pamiec_odczytu
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import status_vat as kartoteka_vat
from eliczydlo.podatki import urzedy
from eliczydlo.zlozenia import model as zlozenia_model

FORMY_OPODATKOWANIA: tuple[str, ...] = ("liniowy", "skala", "ryczalt")
STATUSY_VAT: tuple[str, ...] = ("czynny", "zwolniony", "niezarejestrowany")
CZESTOTLIWOSCI_JPK: tuple[str, ...] = ("miesieczna", "kwartalna")
#: Sposób wpłat ryczałtu (art. 21 ust. 1 i 1a ustawy o zryczałtowanym podatku dochodowym).
WPLATY_RYCZALTU: tuple[str, ...] = ("miesieczna", "kwartalna")
#: Sposób wpłacania zaliczek PIT (art. 44 ustawy o PIT). Logika w `podatki.zaliczki_sposob`.
SPOSOBY_ZALICZEK: tuple[str, ...] = ("miesieczne", "kwartalne", "uproszczone")

#: Rodzaje działalności wyłączone ze zwolnienia podmiotowego (art. 113 ust. 13 ustawy o VAT).
#: Podatnik wskazuje je w profilu; program nie wnioskuje ich z PKD. Wyjątki wewnątrz
#: pozycji (np. energia przy akcyzie, nieruchomości przy budynkach) rozstrzyga podatnik,
#: bo program nie zna przedmiotu każdej faktury. Opis wchodzi do komunikatu odmowy.
WYLACZENIA_ART113_UST13: dict[str, str] = {
    "zalacznik_12": "towary z załącznika nr 12 (pkt 1 lit. a)",
    "akcyza": "towary podlegające podatkowi akcyzowemu (pkt 1 lit. b)",
    "budynki": "budynki, budowle i ich części (pkt 1 lit. c)",
    "tereny_budowlane": "tereny budowlane (pkt 1 lit. d)",
    "nowe_srodki_transportu": "nowe środki transportu (pkt 1 lit. e)",
    "sprzedaz_na_odleglosc": "sprzedaż na odległość wybranych towarów (pkt 1 lit. f)",
    "czesci_pojazdow": "hurtowe i detaliczne części i akcesoria do pojazdów (pkt 1 lit. g)",
    "uslugi_prawnicze": "usługi prawnicze (pkt 2 lit. a)",
    "doradztwo": "usługi doradztwa, poza rolniczym (pkt 2 lit. b)",
    "uslugi_jubilerskie": "usługi jubilerskie (pkt 2 lit. c)",
    "sciaganie_dlugow": "ściąganie długów, w tym factoring (pkt 2 lit. d)",
}

#: Fragment obu komunikatów `RAISE(ABORT, ...)` wyzwalaczy nakładania
#: (`trg_profil_podatkowy_nakladanie_insert`/`_update`, migracja 0026) —
#: zmierzone bezpośrednio na tym stosie (SQLite 3.50, `sqlite3.IntegrityError`
#: z triggera niesie treść `RAISE`, nie generyczny „constraint failed").
#: Rozpoznawanie po TREŚCI, nie po nazwie wyzwalacza, bo `IntegrityError`
#: żadnej nazwy nie podaje.
_PODPIS_NAKLADANIE = "nachodzi na istniejący profil"


@dataclass(frozen=True)
class ProfilPodatkowy:
    id: int
    obowiazuje_od: date
    #: `None` = obowiązuje nadal — patrz docstring modułu.
    obowiazuje_do: date | None
    forma_opodatkowania: str
    status_vat: str
    czestotliwosc_jpk: str
    kod_urzedu_skarbowego: str
    nazwa_urzedu: str
    adres_urzedu: str
    nip_urzedu: str | None
    #: Metoda kasowa (art. 21 ust. 1 ustawy o VAT). `None` = człowiek jeszcze nie
    #: odpowiedział; program nie zakłada żadnej z dwóch odpowiedzi.
    metoda_kasowa: bool | None
    #: Kody z `WYLACZENIA_ART113_UST13`, posortowane. Pusta krotka: podatnik odpowiedział „brak”.
    #: `None`: brak odpowiedzi (wiersz sprzed migracji 0158 albo profil bez statusu zwolnienia).
    wylaczenia_art113: tuple[str, ...] | None = None
    #: Sposób wpłat ryczałtu: `miesieczna` (reguła ustawy) albo `kwartalna` (art. 21 ust. 1a).
    wplaty_ryczaltu: str = "miesieczna"
    #: Sposób wpłacania zaliczek PIT (`podatki.zaliczki_sposob`). `None` = zaliczki miesięczne.
    zaliczki_sposob: str | None = None
    #: Pośrednik z art. 2 pkt 25 lit. b ustawy o VAT (limit 45 000 euro). `None` = brak odpowiedzi.
    posrednik_art2pkt25b: bool | None = None
    #: Odpowiedź na pytanie: czy w roku rozpoczęcia działalności albo w dwóch latach przed nim podatnik prowadził
    #: inną, wcześniejszą niż rozpoczynana, działalność gospodarczą samodzielnie albo jako wspólnik spółki niebędącej
    #: osobą prawną, także małżonek, jeżeli istniała wspólność majątkowa (art. 22k ust. 11 ustawy o PIT).
    #: `None` = brak odpowiedzi; bez niej zaliczki kwartalne w roku rozpoczęcia nie przysługują, chyba że
    #: podatnik jest małym podatnikiem. Program nie zakłada „nie”.
    wczesniejsza_dzialalnosc: bool | None = None

    def obowiazuje(self, dzien: date) -> bool:
        if dzien < self.obowiazuje_od:
            return False
        return self.obowiazuje_do is None or dzien <= self.obowiazuje_do

    @property
    def biezacy(self) -> bool:
        """`True`, gdy profil jest OTWARTY (`obowiazuje_do IS NULL`) —
        nie: „obejmuje dzisiaj". Baza dopuszcza najwyżej jeden taki
        wiersz (`uq_profil_podatkowy_otwarty`), więc to pytanie ma zawsze
        jednoznaczną odpowiedź."""
        return self.obowiazuje_do is None


def _wylaczenia_z_tekstu(tekst: str | None) -> tuple[str, ...] | None:
    if tekst is None:
        return None
    return tuple(k for k in tekst.split(",") if k)


def _z_wiersza(r: sqlite3.Row) -> ProfilPodatkowy:
    return ProfilPodatkowy(
        id=int(r["id"]),
        obowiazuje_od=date.fromisoformat(r["obowiazuje_od"]),
        obowiazuje_do=date.fromisoformat(r["obowiazuje_do"]) if r["obowiazuje_do"] else None,
        forma_opodatkowania=r["forma_opodatkowania"],
        status_vat=r["status_vat"],
        czestotliwosc_jpk=r["czestotliwosc_jpk"],
        kod_urzedu_skarbowego=r["kod_urzedu_skarbowego"],
        nazwa_urzedu=r["nazwa_urzedu"],
        adres_urzedu=r["adres_urzedu"],
        nip_urzedu=r["nip_urzedu"],
        wylaczenia_art113=_wylaczenia_z_tekstu(r["wylaczenia_art113"]),
        metoda_kasowa=None if r["metoda_kasowa"] is None else bool(r["metoda_kasowa"]),
        wplaty_ryczaltu=r["wplaty_ryczaltu"],
        zaliczki_sposob=r["zaliczki_sposob"],
        posrednik_art2pkt25b=None if r["posrednik_art2pkt25b"] is None else bool(r["posrednik_art2pkt25b"]),
        wczesniejsza_dzialalnosc=None if r["wczesniejsza_dzialalnosc"] is None else bool(r["wczesniejsza_dzialalnosc"]),
    )


def _sprawdz_pola(
    *,
    forma_opodatkowania: str,
    status_vat: str,
    czestotliwosc_jpk: str,
    kod_urzedu_skarbowego: str,
    nazwa_urzedu: str,
    adres_urzedu: str,
    metoda_kasowa: bool | None,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wplaty_ryczaltu: str = "miesieczna",
    zaliczki_sposob: str | None = None,
) -> None:
    if wplaty_ryczaltu not in WPLATY_RYCZALTU:
        raise NieprawidloweDaneError(
            f"Sposób wpłat ryczałtu „{wplaty_ryczaltu}” jest nieznany. Dopuszczalne: "
            + ", ".join(WPLATY_RYCZALTU) + ".", kod="podatki.profil"
        )
    if zaliczki_sposob is not None and zaliczki_sposob not in SPOSOBY_ZALICZEK:
        raise NieprawidloweDaneError(
            f"Sposób zaliczek „{zaliczki_sposob}” jest nieznany. Dopuszczalne: "
            + ", ".join(SPOSOBY_ZALICZEK) + ".", kod="podatki.profil"
        )
    if forma_opodatkowania not in FORMY_OPODATKOWANIA:
        raise NieprawidloweDaneError(
            f"Forma opodatkowania „{forma_opodatkowania}” jest nieznana. Dopuszczalne: "
            + ", ".join(FORMY_OPODATKOWANIA) + ".", kod="podatki.profil"
        )
    if status_vat not in STATUSY_VAT:
        raise NieprawidloweDaneError(
            f"Status VAT „{status_vat}” jest nieznany. Dopuszczalne: "
            + ", ".join(STATUSY_VAT) + ".", kod="podatki.profil"
        )
    if czestotliwosc_jpk not in CZESTOTLIWOSCI_JPK:
        raise NieprawidloweDaneError(
            f"Częstotliwość JPK „{czestotliwosc_jpk}” jest nieznana. Dopuszczalne: "
            + ", ".join(CZESTOTLIWOSCI_JPK) + ".", kod="podatki.profil"
        )
    if not kod_urzedu_skarbowego.strip():
        raise NieprawidloweDaneError("Kod urzędu skarbowego nie może być pusty.", kod="podatki.profil")
    if not nazwa_urzedu.strip():
        raise NieprawidloweDaneError("Nazwa urzędu skarbowego nie może być pusta.", kod="podatki.profil")
    if not adres_urzedu.strip():
        raise NieprawidloweDaneError("Adres urzędu skarbowego nie może być pusty.", kod="podatki.profil")
    nieznane = [k for k in (wylaczenia_art113 or ()) if k not in WYLACZENIA_ART113_UST13]
    if nieznane:
        raise NieprawidloweDaneError(
            "Nieznany rodzaj działalności wyłączonej z art. 113 ust. 13: "
            + ", ".join(nieznane) + ". Dopuszczalne: "
            + ", ".join(WYLACZENIA_ART113_UST13) + ".", kod="podatki.profil"
        )
    if status_vat == "zwolniony" and wylaczenia_art113:
        opisy = "; ".join(WYLACZENIA_ART113_UST13[k] for k in wylaczenia_art113)
        raise NieprawidloweDaneError(
            "Status VAT „zwolniony” nie przysługuje przy działalności wyłączonej z art. 113 "
            "ust. 13 ustawy o VAT: " + opisy + ". Ustaw status „czynny” i złóż VAT-R.",
            kod="podatki.profil.zwolnienie_wylaczone"
        )
    sprawdz_metode_kasowa_profilu(
        status_vat=status_vat, czestotliwosc_jpk=czestotliwosc_jpk, metoda_kasowa=metoda_kasowa
    )


def _wstaw(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    forma_opodatkowania: str,
    status_vat: str,
    czestotliwosc_jpk: str,
    kod_urzedu_skarbowego: str,
    nazwa_urzedu: str,
    adres_urzedu: str,
    nip_urzedu: str | None,
    wylaczenia_art113: tuple[str, ...] | None,
    metoda_kasowa: bool | None,
    wplaty_ryczaltu: str = "miesieczna",
    zaliczki_sposob: str | None,
    posrednik_art2pkt25b: bool | None,
    wczesniejsza_dzialalnosc: bool | None,
) -> int:
    """INSERT jednego profilu — bez otwierania własnej transakcji, bo
    wołający czasem musi połączyć go z
    wcześniejszym `UPDATE` w jednym bloku."""
    _sprawdz_pola(
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
        wylaczenia_art113=wylaczenia_art113,
        metoda_kasowa=metoda_kasowa,
        wplaty_ryczaltu=wplaty_ryczaltu,
        zaliczki_sposob=zaliczki_sposob,
    )
    if obowiazuje_do is not None and obowiazuje_do < obowiazuje_od:
        raise NieprawidloweDaneError(
            f"Data końca {obowiazuje_do.isoformat()} jest wcześniejsza niż data "
            f"początku {obowiazuje_od.isoformat()}.", kod="podatki.profil"
        )
    _sprawdz_granice_sasiadow(
        conn,
        obowiazuje_od=obowiazuje_od,
        obowiazuje_do=obowiazuje_do,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        metoda_kasowa=metoda_kasowa,
    )
    try:
        kursor = conn.execute(
            "INSERT INTO profil_podatkowy "
            "(obowiazuje_od, obowiazuje_do, forma_opodatkowania, status_vat, "
            "czestotliwosc_jpk, kod_urzedu_skarbowego, nazwa_urzedu, adres_urzedu, "
            "nip_urzedu, wylaczenia_art113, metoda_kasowa, wplaty_ryczaltu, zaliczki_sposob, "
            "posrednik_art2pkt25b, wczesniejsza_dzialalnosc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                obowiazuje_od.isoformat(),
                obowiazuje_do.isoformat() if obowiazuje_do else None,
                forma_opodatkowania,
                status_vat,
                czestotliwosc_jpk,
                kod_urzedu_skarbowego.strip(),
                nazwa_urzedu.strip(),
                adres_urzedu.strip(),
                (nip_urzedu or "").strip() or None,
                None if wylaczenia_art113 is None else ",".join(sorted(set(wylaczenia_art113))),
                None if metoda_kasowa is None else int(metoda_kasowa),
                wplaty_ryczaltu,
                zaliczki_sposob,
                None if posrednik_art2pkt25b is None else int(posrednik_art2pkt25b),
                None if wczesniejsza_dzialalnosc is None else int(wczesniejsza_dzialalnosc),
            ),
        )
    except sqlite3.IntegrityError as kolizja:
        if _PODPIS_NAKLADANIE not in str(kolizja):
            raise
        raise PodatkiError(str(kolizja), kod="podatki.nakladanie_okresow_profilu") from kolizja
    return wymagany_lastrowid(kursor)


def zapisz(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    obowiazuje_do: date | None = None,
    forma_opodatkowania: str,
    status_vat: str,
    czestotliwosc_jpk: str,
    kod_urzedu_skarbowego: str,
    nazwa_urzedu: str,
    adres_urzedu: str,
    nip_urzedu: str | None = None,
    wylaczenia_art113: tuple[str, ...] | None = None,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str = "miesieczna",
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    od_dzialalnosci: date | None = None,
) -> int:
    """Zapisuje jeden profil podatkowy i zwraca jego `id`.

    Nie sprawdza, czy istnieje już otwarty profil — jeżeli tak, baza
    odmówi przez `uq_profil_podatkowy_otwarty` (nakładanie z otwartym
    profilem trafia zresztą już w wyzwalacz `trg_..._nakladanie_insert`,
    bo dwa otwarte okresy zawsze się nakładają). Do zamykania bieżącego i
    otwierania nowego jedną operacją służy `zaplanuj_zmiane`.

    `od_dzialalnosci` (dzień rozpoczęcia działalności) dotyczy profilu bez daty końca, zaczynającego się w
    dniu startu albo później, gdy istnieje już późniejszy profil i żaden profil nie zaczyna się wcześniej. Wtedy profil kończy się dzień przed najwcześniejszym
    późniejszym profilem zamiast nakładać się na niego; zmiana formy i przejście na ryczałt sprawdzają się względem
    późniejszego profilu jak przy `zaplanuj_zmiane`. Bez `od_dzialalnosci` zachowanie jest dotychczasowe.
    """
    if (
        od_dzialalnosci is not None
        and obowiazuje_do is None
        and obowiazuje_od >= od_dzialalnosci
        and not any(p.obowiazuje_od < obowiazuje_od for p in lista(conn))
    ):
        nastepny = _pierwszy_profil_po(conn, obowiazuje_od)
        if nastepny is not None:
            obowiazuje_do = nastepny.obowiazuje_od - timedelta(days=1)
            _sprawdz_zmiane_formy_pit(
                poprzednia=forma_opodatkowania,
                nowa=nastepny.forma_opodatkowania,
                obowiazuje_od=nastepny.obowiazuje_od,
            )
            _sprawdz_przejscie_na_ryczalt(
                poprzednia=forma_opodatkowania,
                nowa=nastepny.forma_opodatkowania,
                obowiazuje_od=nastepny.obowiazuje_od,
                poczatek_otwartego=obowiazuje_od,
                od_dzialalnosci=od_dzialalnosci,
            )
    with transakcja(conn):
        return _wstaw(
            conn,
            obowiazuje_od=obowiazuje_od,
            obowiazuje_do=obowiazuje_do,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego,
            nazwa_urzedu=nazwa_urzedu,
            adres_urzedu=adres_urzedu,
            nip_urzedu=nip_urzedu,
            wylaczenia_art113=wylaczenia_art113,
            metoda_kasowa=metoda_kasowa,
            wplaty_ryczaltu=wplaty_ryczaltu,
            zaliczki_sposob=zaliczki_sposob,
            posrednik_art2pkt25b=posrednik_art2pkt25b,
            wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
        )


#: Gdzie poprawia się zapisany profil, w trzech klientach. Nowy profil nie może zacząć się w dniu początku otwartego.
_JAK_POPRAWIC_PROFIL = (
    "poleceniem `podatki profil popraw` (w oknie „Popraw zaznaczony profil…”, na stronie „Popraw profil”)"
)


def _sprawdz_zmiane_formy_pit(
    *, poprzednia: str, nowa: str, obowiazuje_od: date
) -> None:
    """Zmiana między liniowym a skalą wchodzi tylko od 1 stycznia. Wybór liniowego składa się
    w terminie do 20. dnia miesiąca po pierwszym przychodzie w roku, a rezygnacja działa w kolejnym
    roku (art. 9a ustawy o PIT). Zmiana w środku roku dałaby rok z dwiema formami, więc odmawiamy przy
    zapisie. Formę profilu, który ma obowiązywać od początku inaczej, poprawia `popraw`, a nie nowy profil."""
    if {poprzednia, nowa} != {"liniowy", "skala"}:
        return
    if obowiazuje_od.month != 1 or obowiazuje_od.day != 1:
        raise NieprawidloweDaneError(
            f"Zmiana formy {poprzednia} → {nowa} od {obowiazuje_od.isoformat()} jest możliwa tylko od "
            "1 stycznia. Wybór liniowego obejmuje cały rok, w którym przypada pierwszy przychód, a rezygnacja "
            "działa od następnego roku (art. 9a ust. 2–2b ustawy o PIT). Utrata prawa do liniowego w roku z usług dla "
            "byłego pracodawcy (art. 9a ust. 3) daje skalę od początku roku, czyli od 1 stycznia tego roku. "
            "Profil, który w tym roku zaczyna się 1 stycznia albo później, popraw w miejscu "
            f"{_JAK_POPRAWIC_PROFIL}. Gdy profil zaczął się wcześniej, zaplanuj zmianę na 1 stycznia.",
            kod="podatki.profil",
        )


def _sprawdz_przejscie_na_ryczalt(
    *,
    poprzednia: str,
    nowa: str,
    obowiazuje_od: date,
    poczatek_otwartego: date,
    od_dzialalnosci: date | None,
) -> None:
    """Wybór ryczałtu dotyczy roku podatkowego: oświadczenie składa się do 20. dnia miesiąca po miesiącu pierwszego
    przychodu w roku, a jeśli pierwszy przychód był w grudniu, do końca roku (art. 9 ust. 1 ustawy o zryczałtowanym podatku
    dochodowym od niektórych przychodów osiąganych przez osoby fizyczne). Przejście ze skali albo liniowego na ryczałt w
    środku roku dawałoby rok z dwiema formami, więc odmawiamy. Wyjątek: pierwszy profil roku rozpoczęcia działalności,
    bo jego pierwszy przychód może przypaść później niż dzień startu. Kierunek z ryczałtu na skalę w trakcie roku zostaje."""
    if poprzednia not in ("liniowy", "skala") or nowa != "ryczalt":
        return
    if obowiazuje_od.month == 1 and obowiazuje_od.day == 1:
        return
    if od_dzialalnosci is not None and poczatek_otwartego == od_dzialalnosci and obowiazuje_od.year == od_dzialalnosci.year:
        return
    raise NieprawidloweDaneError(
        f"Przejście z {poprzednia} na ryczałt od {obowiazuje_od.isoformat()} jest możliwe tylko od 1 stycznia. "
        "Wybór ryczałtu obejmuje cały rok podatkowy, a oświadczenie składa się do 20. dnia miesiąca po miesiącu "
        "pierwszego przychodu w roku (art. 9 ust. 1 ustawy o zryczałtowanym podatku dochodowym od niektórych przychodów "
        "osiąganych przez osoby fizyczne). Zmianę zaplanuj od 1 stycznia.",
        kod="podatki.profil.ryczalt_w_trakcie_roku",
    )


def _pierwszy_dzien_kwartalu(dzien: date) -> date:
    return date(dzien.year, (dzien.month - 1) // 3 * 3 + 1, 1)


def _poczatek_serii_kwartalnej(conn: sqlite3.Connection, poczatek_otwartego: date) -> date:
    """Początek ciągłej serii profili kwartalnych czynnych, która kończy się profilem od `poczatek_otwartego`.
    Zmiana urzędu w trakcie kwartalnych nie przerywa deklaracji kwartalnych, więc liczy się od pierwszego profilu
    serii. Profil bez statusu `czynny` przerywa serię: taki podatnik nie składa deklaracji kwartalnych, więc jego
    okres nie wlicza się do 4 kwartałów (art. 99 ust. 4 ustawy o VAT)."""
    poczatek = poczatek_otwartego
    while True:
        poprzedni = conn.execute(
            "SELECT obowiazuje_od, czestotliwosc_jpk, status_vat FROM profil_podatkowy WHERE obowiazuje_do = ?",
            ((poczatek - timedelta(days=1)).isoformat(),),
        ).fetchone()
        if poprzedni is None or poprzedni[1] != "kwartalna" or poprzedni[2] != "czynny":
            return poczatek
        poczatek = date.fromisoformat(poprzedni[0])


def poczatek_serii_kwartalnej_okresu(conn: sqlite3.Connection, okres: str) -> str | None:
    """`RRRR-MM` pierwszego miesiąca serii kwartalnych profili, do której należy profil obejmujący pierwszy dzień `okres`,
    albo `None`, gdy ten profil nie jest kwartalny albo go nie ma. Seria zaczyna się od pierwszego kwartału po profilu
    miesięcznym, a zmiana urzędu w trakcie kwartalnych jej nie przerywa (`_poczatek_serii_kwartalnej`)."""
    profil = _profil_obejmujacy(conn, date(int(okres[:4]), int(okres[5:7]), 1), 0)
    if profil is None or profil.czestotliwosc_jpk != "kwartalna":
        return None
    return f"{_poczatek_serii_kwartalnej(conn, profil.obowiazuje_od):%Y-%m}"


def ostrzezenia_powrotu_na_kwartalne(conn: sqlite3.Connection, *, profil_miesieczny_id: int) -> tuple[str, ...]:
    """Ostrzeżenie, gdy profil miesięczny został obowiązkowym przejściem (art. 99 ust. 3c–3e), a zmiana wraca na
    kwartalne. Przepisy: próg załącznika nr 15 wyklucza kwartalne przy przekroczeniu w kwartale i 4 poprzednich (ust. 3a pkt 2);
    import z art. 33a — 12 miesięcy po ostatnim miesiącu kwartału importu (ust. 4a); brak terminala — 6 miesięcy po
    ostatnim miesiącu kwartału stwierdzenia (ust. 4b). Program nie zna dat importu ani stwierdzenia, więc ostrzega, nie odmawia.
    Podstawa jest w dzienniku, bo nie jest polem profilu: bierze się najnowszy wpis z `podstawa_przejscia` tego profilu."""
    for (dane_po,) in conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE encja = 'profil_podatkowy' AND encja_id = ? "
        "AND dane_po LIKE '%podstawa_przejscia%' ORDER BY id DESC",
        (profil_miesieczny_id,),
    ):
        podstawa = json.loads(dane_po).get("podstawa_przejscia")
        if podstawa is None:
            continue
        if podstawa == "prog_zal15":
            return (
                "Miesięczne rozliczanie weszło z progu załącznika nr 15. Kwartalne wróci tylko wtedy, gdy w tym kwartale "
                "i w 4 poprzedzających go kwartałach w żadnym miesiącu dostawy z załącznika nr 15 bez VAT nie przekroczą "
                "50 000 zł (art. 99 ust. 3a pkt 2 ustawy o VAT). Przy JPK_V7K program to sprawdzi.",
            )
        if podstawa == "import_33a":
            return (
                "Miesięczne rozliczanie weszło z importu (art. 33a). Kwartalne wolno składać najwcześniej po 12 miesiącach "
                "od ostatniego miesiąca kwartału importu (art. 99 ust. 4a ustawy o VAT). Datę importu sprawdź sam, program jej nie zna.",
            )
        if podstawa == "brak_terminala":
            return (
                "Miesięczne rozliczanie weszło z braku możliwości zapłaty instrumentem płatniczym (art. 19a Prawa przedsiębiorców). "
                "Kwartalne wolno składać najwcześniej po 6 miesiącach od ostatniego miesiąca kwartału stwierdzenia "
                "(art. 99 ust. 4b ustawy o VAT). Datę stwierdzenia sprawdź sam, program jej nie zna.",
            )
        return ()
    return ()


def _najwczesniejszy_powrot(conn: sqlite3.Connection, poczatek_otwartego: date) -> date:
    """Pierwszy dzień miesiąca, od którego wolno wrócić z kwartalnych na miesięczne: po 4 pełnych kwartałach
    z deklaracjami kwartalnymi, liczonych od początku serii (art. 99 ust. 4 ustawy o VAT)."""
    kwartal = _pierwszy_dzien_kwartalu(_poczatek_serii_kwartalnej(conn, poczatek_otwartego))
    return date(kwartal.year + 1, kwartal.month, 1)



def _pola_zalezne_od_formy(
    poprzednia: str | None, nowa: str, wplaty: str, zaliczki: str | None
) -> tuple[str, str | None]:
    """Pola, których sens zależy od formy, przy zmianie formy dostają wartość pasującą do nowej formy. Ryczałt nie ma
    zaliczek PIT (zaliczki dotyczą liniowego i skali), więc przy wejściu w ryczałt sposób zaliczek przechodzi na `None`.
    Poza ryczałtem nie ma sposobu wpłat ryczałtu, więc przy wyjściu z ryczałtu wraca wartość domyślna `miesieczna`."""
    if poprzednia == nowa:
        return wplaty, zaliczki
    if nowa == "ryczalt":
        return wplaty, None
    if poprzednia == "ryczalt":
        return "miesieczna", zaliczki
    return wplaty, zaliczki


#: Podstawy powrotu z kwartalnych na miesięczne (art. 99 ust. 3c–3e, 4 i 5 ustawy o VAT; ust. 6 pkt 2 odsyła
#: do ust. 5 dla podatnika ryczałtu od dochodów spółek, gdy przekroczył kwotę z ust. 3 pkt 2).
#: Podstawę podaje podatnik jawnie, a program jej nie weryfikuje: nie liczy progu załącznika nr 15,
#: importu, braku terminala ani limitu sprzedaży. Kod zapisuje się w `dziennik_zdarzen`, nie w profilu.
PODSTAWA_DOBROWOLNA = "dobrowolny"
PODSTAWY_OBOWIAZKOWE: dict[str, str] = {
    "prog_zal15": "art. 99 ust. 3c: dostawy towarów z załącznika nr 15 przekroczyły 50 000 zł",
    "import_33a": "art. 99 ust. 3d: import towarów na zasadach art. 33a ust. 1",
    "brak_terminala": "art. 99 ust. 3e: brak zapłaty instrumentem płatniczym (art. 19a ustawy Prawo przedsiębiorców)",
    "limit_sprzedazy": (
        "art. 99 ust. 5 i 6 pkt 2: wartość sprzedaży przekroczyła kwotę z art. 2 pkt 25 (przy ryczałcie od dochodów spółek "
        "kwotę z ust. 3 pkt 2)"
    ),
}
PODSTAWY_POWROTU_NA_MIESIECZNE: tuple[str, ...] = (PODSTAWA_DOBROWOLNA, *PODSTAWY_OBOWIAZKOWE)


def _opis_podstaw_obowiazkowych() -> str:
    return "; ".join(f"{kod} ({opis})" for kod, opis in PODSTAWY_OBOWIAZKOWE.items())


def _sprawdz_powrot_na_miesieczne(
    conn: sqlite3.Connection,
    *,
    poczatek_otwartego: date,
    obowiazuje_od: date,
    metoda_kasowa_otwartego: bool,
    podstawa: str | None,
) -> None:
    """Powrót z kwartalnych na miesięczne. Podatnik z metodą kasową (art. 99 ust. 2) nie podlega
    ust. 4, więc jego rezygnacja z kasowej nie czeka na 4 kwartały. Przejście obowiązkowe (ust. 3c–3e, 5)
    wchodzi od wskazanego kwartału bez względu na liczbę kwartałów. Dobrowolny powrót (ust. 4) wchodzi
    dopiero po upływie 4 kwartałów z deklaracjami kwartalnymi; przed tym terminem program odmawia bez
    podstawy albo z podstawą „dobrowolny”, podając podstawy obowiązkowe."""
    if metoda_kasowa_otwartego:
        if podstawa == PODSTAWA_DOBROWOLNA:
            raise NieprawidloweDaneError(
                "Podstawa „dobrowolny” (art. 99 ust. 4 ustawy o VAT) nie dotyczy podatnika z metodą kasową: "
                "ust. 4 obejmuje tylko podatników z ust. 3. Zostaw podstawę pustą albo podaj obowiązkową: "
                f"{_opis_podstaw_obowiazkowych()}.", kod="podatki.profil"
            )
        return
    if podstawa in PODSTAWY_OBOWIAZKOWE:
        return
    najwczesniej = _najwczesniejszy_powrot(conn, poczatek_otwartego)
    if obowiazuje_od >= najwczesniej:
        return
    wstep = (
        "Dobrowolny powrót (art. 99 ust. 4) przed tym terminem nie wchodzi. "
        if podstawa == PODSTAWA_DOBROWOLNA
        else "Bez podstawy program nie zgaduje, czy przejście jest obowiązkowe. "
    )
    raise NieprawidloweDaneError(
        f"Powrót z kwartalnych na miesięczne od {obowiazuje_od.isoformat()} jest możliwy najwcześniej "
        f"od {najwczesniej.isoformat()}. {wstep}Przed tym terminem przejście wchodzi tylko z podstawy "
        "obowiązkowej, którą podajesz jawnie (w CLI --podstawa-przejscia, w oknie i na stronie pole "
        f"„Podstawa przejścia”): {_opis_podstaw_obowiazkowych()}.", kod="podatki.profil"
    )


def _profil_obejmujacy(conn: sqlite3.Connection, dzien: date, wykluczony_id: int) -> ProfilPodatkowy | None:
    # Połączenie należy do wołającego, który może czytać krotkami: `row_factory` wraca do jego wartości.
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT * FROM profil_podatkowy WHERE obowiazuje_od <= ? "
            "AND COALESCE(obowiazuje_do, '9999-12-31') >= ? AND id != ? ORDER BY obowiazuje_od DESC LIMIT 1",
            (dzien.isoformat(), dzien.isoformat(), wykluczony_id),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    return None if wiersz is None else _z_wiersza(wiersz)


def _sprawdz_granice_sasiadow(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    obowiazuje_do: date | None,
    status_vat: str,
    czestotliwosc_jpk: str,
    metoda_kasowa: bool | None,
    wykluczony_id: int = 0,
) -> None:
    """Pilnuje granicy kwartału z OBU sąsiadami profilu: poprzednim (obejmuje dzień przed
    `obowiazuje_od`) i następnym (zaczyna się dzień po `obowiazuje_do`). Zapis wstawiony między
    profile zmienia obie granice, więc sprawdza się obie; zapis bez daty końca sprawdza tylko poprzedni.
    `wykluczony_id` to profil, który jest korygowany, i nie jest sam sobie sąsiadem."""
    poprzedni = _profil_obejmujacy(conn, obowiazuje_od - timedelta(days=1), wykluczony_id)
    if poprzedni is not None:
        kartoteka_vat.sprawdz_granice_zmiany_metody(
            poprzedni_status=poprzedni.status_vat,
            nowy_status=status_vat,
            poprzednia=poprzedni.czestotliwosc_jpk,
            nowa=czestotliwosc_jpk,
            poprzednia_kasowa=poprzedni.metoda_kasowa,
            nowa_kasowa=metoda_kasowa,
            obowiazuje_od=obowiazuje_od,
        )
    if obowiazuje_do is None:
        return
    poprzednie = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        wiersz = conn.execute(
            "SELECT * FROM profil_podatkowy WHERE obowiazuje_od = ? AND id != ?",
            ((obowiazuje_do + timedelta(days=1)).isoformat(), wykluczony_id),
        ).fetchone()
    finally:
        conn.row_factory = poprzednie
    if wiersz is None:
        return
    nastepny = _z_wiersza(wiersz)
    kartoteka_vat.sprawdz_granice_zmiany_metody(
        poprzedni_status=status_vat,
        nowy_status=nastepny.status_vat,
        poprzednia=czestotliwosc_jpk,
        nowa=nastepny.czestotliwosc_jpk,
        poprzednia_kasowa=metoda_kasowa,
        nowa_kasowa=nastepny.metoda_kasowa,
        obowiazuje_od=nastepny.obowiazuje_od,
    )


def _sprawdz_zaliczki_uproszczone(
    conn: sqlite3.Connection,
    *,
    forma_przed: str,
    forma_po: str,
    sposob_przed: str,
    sposob_po: str,
    od: date,
    do: date | None,
    wykluczony_id: int,
) -> None:
    """Zaliczki uproszczone (art. 44 ust. 6c pkt 2 ustawy o PIT) obowiązują przez cały rok podatkowy. Zmiana
    sposobu na uproszczony albo z niego jest więc możliwa tylko wtedy, gdy wszystkie nieryczałtowe profile
    obejmujące te same lata mają ten sam sposób. Taką samą regułę liczy `zaplanuj_zmiane` (wobec profilu,
    który domyka). Korekta (`popraw`) jej nie egzekwuje: zapisuje stan z ostrzeżeniem (`sprzeczne_z_profilem`),
    bo zapisana korekta nie zmienia sąsiadów. Ryczałt zaliczek tego rodzaju nie ma, więc go pomija.

    Wywołujący woła funkcję po zapisie zmian w bazie, a `wykluczony_id` to profil, który jest zmieniany, i nie jest
    sam sobie sąsiadem. Odmowa przerywa transakcję wywołującego, więc bez zapisu."""
    if "ryczalt" in (forma_przed, forma_po):
        return
    if sposob_przed == sposob_po or "uproszczone" not in (sposob_przed, sposob_po):
        return
    for sasiad in _nieryczaltowe_w_latach(conn, od=od, do=do, wykluczony_id=wykluczony_id):
        sposob_sasiada = sasiad.zaliczki_sposob or "miesieczne"
        if sposob_sasiada != sposob_po:
            raise NieprawidloweDaneError(
                "Uproszczona forma wpłacania zaliczek obowiązuje przez cały rok podatkowy (art. 44 ust. 6c pkt 2 "
                f"ustawy o PIT). Profil od {sasiad.obowiazuje_od.isoformat()} ma w tym roku sposób „{sposob_sasiada}”, a zmiana na "
                f"„{sposob_po}” jest możliwa od 1 stycznia i tylko wtedy, gdy wszystkie profile nieryczałtowe "
                "w tym roku mają ten sam sposób. Bez zmiany zostaw pole puste.",
                kod="podatki.profil",
            )


def _nieryczaltowe_w_latach(
    conn: sqlite3.Connection, *, od: date, do: date | None, wykluczony_id: int
) -> tuple[ProfilPodatkowy, ...]:
    """Profile nieryczałtowe, których lata obejmują lata od `od` do `do` (całe lata: od 1 stycznia do 31 grudnia),
    bez `wykluczony_id`. Ryczałt zaliczek tego rodzaju nie ma, więc go pomija. Posortowane po początku."""
    rok_od = date(od.year, 1, 1)
    koniec_lat = date.max if do is None else date(do.year, 12, 31)
    wynik = [
        p
        for p in lista(conn)
        if p.id != wykluczony_id
        and p.forma_opodatkowania != "ryczalt"
        and p.obowiazuje_od <= koniec_lat
        and (p.obowiazuje_do is None or p.obowiazuje_do >= rok_od)
    ]
    return tuple(sorted(wynik, key=lambda p: p.obowiazuje_od))


def _sprzeczny_sposob(sposob: str, sposob_sasiada: str) -> bool:
    """Różne sposoby zaliczek, z których jeden to uproszczone: taki układ w jednym roku jest niedozwolony."""
    return sposob != sposob_sasiada and "uproszczone" in (sposob, sposob_sasiada)


def opis_profilu(profil: ProfilPodatkowy) -> str:
    """Id, daty i sposób profilu w zdaniu ostrzeżenia albo odmowy. Brak sposobu to miesięczne, jak w programie."""
    koniec = "bez końca" if profil.obowiazuje_do is None else f"do {profil.obowiazuje_do.isoformat()}"
    return (
        f"profil nr {profil.id} od {profil.obowiazuje_od.isoformat()} {koniec}, "
        f"sposób „{profil.zaliczki_sposob or 'miesieczne'}”"
    )


def sprzeczne_z_profilem(conn: sqlite3.Connection, profil: ProfilPodatkowy) -> tuple[ProfilPodatkowy, ...]:
    """Nieryczałtowe profile z tych samych lat co `profil`, których sposób zaliczek jest sprzeczny z jego sposobem
    (`_sprzeczny_sposob`). Korekta zapisuje taki stan z ostrzeżeniem, a nie odmawia. Ryczałt nie ma zaliczek tego
    rodzaju, więc dla profilu ryczałtowego nic nie zwraca."""
    if profil.forma_opodatkowania == "ryczalt":
        return ()
    sposob = profil.zaliczki_sposob or "miesieczne"
    return tuple(
        sasiad
        for sasiad in _nieryczaltowe_w_latach(
            conn, od=profil.obowiazuje_od, do=profil.obowiazuje_do, wykluczony_id=profil.id
        )
        if _sprzeczny_sposob(sposob, sasiad.zaliczki_sposob or "miesieczne")
    )


def sprzeczne_sposoby_zaliczek_roku(conn: sqlite3.Connection, rok: int) -> tuple[ProfilPodatkowy, ...]:
    """Nieryczałtowe profile roku `rok`, gdy mają różne sposoby zaliczek i jednym z nich jest uproszczone. Uproszczona
    forma obowiązuje przez cały rok, więc taki rok nie ma jednego sposobu. Pusta krotka, gdy rok jest zgodny."""
    profile = _nieryczaltowe_w_latach(conn, od=date(rok, 1, 1), do=date(rok, 12, 31), wykluczony_id=0)
    sposoby = {p.zaliczki_sposob or "miesieczne" for p in profile}
    return profile if len(sposoby) > 1 and "uproszczone" in sposoby else ()


def wymagaj_zgodnego_sposobu_zaliczek(conn: sqlite3.Connection, rok: int) -> None:
    """Zaliczki i PIT-36L za `rok` z niezgodnymi sposobami nie są liczone, także poza miesiącem, w którym zgodność
    się psuje. Odmowa mówi, które profile trzeba poprawić."""
    sprzeczne = sprzeczne_sposoby_zaliczek_roku(conn, rok)
    if sprzeczne:
        raise PodatkiError(
            f"Profile roku {rok} mają różne sposoby wpłacania zaliczek, a uproszczona forma obowiązuje przez cały "
            "rok podatkowy (art. 44 ust. 6c pkt 2 ustawy o PIT): "
            + "; ".join(opis_profilu(p) for p in sprzeczne)
            + ". Dopóki sposób nie będzie jednakowy, program nie liczy zaliczek ani PIT-36L za ten rok. "
            "Popraw profile poleceniem `podatki profil popraw`.",
            kod="podatki.profil.sposob_zaliczek_sprzeczny",
        )


@dataclass(frozen=True)
class ZaplanowanaZmiana:
    """Wynik `zaplanuj_zmiane_z_wynikiem`: co zmiana zapisała, a nie tylko id nowego profilu.

    `profil` to stan po zmianie profilu, który zmiana założyła (`nowy`) albo skorygowała w miejscu (1 stycznia).
    `zastapiony` to stan otwartego profilu sprzed zmiany, od którego nowy profil przejął miesiące (`None`, gdy nic
    nie przejął). Od jego formy zależy, czy zmiana dotyka miesięcy już rozliczonych w DRA.
    `pary` to (przed, po) każdego ISTNIEJĄCEGO profilu, który zmiana zmieniła: skorygowanego w miejscu, domkniętego
    albo zmienionego formą w tym roku. Nowego profilu tu nie ma."""

    profil: ProfilPodatkowy
    nowy: bool
    zastapiony: ProfilPodatkowy | None
    pary: tuple[tuple[ProfilPodatkowy, ProfilPodatkowy], ...]


def stan_profili(conn: sqlite3.Connection) -> dict[int, ProfilPodatkowy]:
    """Wszystkie profile po id. Stan przed zmianą porównany z tym po niej pokazuje każdy istniejący profil, który
    zmiana ruszyła, także ten, którego nie wskazano wprost (`_ustaw_forme_roku`, domknięcie otwartego)."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute("SELECT * FROM profil_podatkowy ORDER BY id").fetchall()
    return {p.id: p for p in (_z_wiersza(w) for w in wiersze)}


def zaplanuj_zmiane_z_wynikiem(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
    od_dzialalnosci: date | None = None,
) -> ZaplanowanaZmiana:
    """Domyka bieżący OTWARTY profil dniem POPRZEDZAJĄCYM `obowiazuje_od`
    i zakłada nowy, otwarty — jedna operacja, jedna transakcja (`core
    .transakcja` zagnieżdża się przez `SAVEPOINT`, więc `_wstaw` niżej
    dzieli blok z `UPDATE`).

    Od 1 stycznia zmiana obejmuje cały rok: zamknięty profil, który obejmuje ten dzień, oddaje mu swój ogon, a profil
    zaczynający się tego dnia jest korygowany jak `popraw`. Pozostałe profile tego roku dostają nową formę liniowy
    albo skala, a ich dane i daty zostają. Każdy rok objęty zmianą ma jedną formę; złożony plik za okres blokuje zmianę.

    Gdy nie ma dziś żadnego otwartego profilu, po prostu zakłada nowy —
    „zaplanuj zmianę" bez czego zmienić jest zwykłym założeniem
    pierwszego profilu.

    Data wsteczna przelicza od `obowiazuje_od` także miesiące, za które nie złożono pliku: poprzedni profil zamyka
    się dniem PRZED nowym początkiem, a miesiące od `obowiazuje_od` liczy nowy. Złożony plik (zeznanie roczne, JPK,
    DRA) ogranicza zmianę albo wymaga korekty, jak mówi komunikat odmowy.

    Brak wartości (`None`) w formie, statusie VAT, częstotliwości, danych urzędu, `nip_urzedu`, `wylaczenia_art113` i
    `metoda_kasowa` znaczy „bez zmian”: wartość bierze się z profilu, który zmiana zastępuje. Bez takiego profilu brak
    formy, statusu, częstotliwości albo danych urzędu to odmowa. Czyszczenie NIP i odpowiedzi o wyłączenia to osobne flagi
    `wyczysc_*`. `od_dzialalnosci`
    (dzień rozpoczęcia działalności z configu) nie pozwala założyć profilu od 1 stycznia sprzed działalności."""
    if wyczysc_nip and nip_urzedu is not None:
        raise NieprawidloweDaneError(
            "Podano NIP urzędu i zarazem wskazano jego wyczyszczenie. Wybierz jedno.",
            kod="podatki.profil.nip_sprzeczny",
        )
    if wyczysc_wylaczenia_art113 and wylaczenia_art113 is not None:
        raise NieprawidloweDaneError(
            "Podano odpowiedź o wyłączenia z art. 113 ust. 13 i zarazem wskazano jej wyczyszczenie. Wybierz jedno.",
            kod="podatki.profil.wylaczenia_sprzeczne",
        )
    if podstawa_przejscia is not None and podstawa_przejscia not in PODSTAWY_POWROTU_NA_MIESIECZNE:
        raise NieprawidloweDaneError(
            f"Nieznana podstawa przejścia „{podstawa_przejscia}”. Dopuszczalne: "
            f"{', '.join(PODSTAWY_POWROTU_NA_MIESIECZNE)}.", kod="podatki.profil"
        )
    with transakcja(conn):
        przed_stan = stan_profili(conn)
        conn.row_factory = sqlite3.Row
        jan1 = obowiazuje_od.month == 1 and obowiazuje_od.day == 1
        otwarty = _profil_domykany(conn, obowiazuje_od)
        istniejacy = _profil_od_dnia(conn, obowiazuje_od) if jan1 and otwarty is None else None
        # Brak formy, statusu, częstotliwości i danych urzędu to „bez zmian”: wartość bierze się z profilu, który zmiana
        # zastępuje albo koryguje. Bez takiego profilu brak wartości to odmowa (`_bez_zmian`).
        zastepowany_wiersz = otwarty if otwarty is not None else istniejacy
        zastepowany = None if zastepowany_wiersz is None else _z_wiersza(zastepowany_wiersz)
        forma_opodatkowania = _bez_zmian(forma_opodatkowania, zastepowany, "forma_opodatkowania", "formę opodatkowania")
        status_vat = _bez_zmian(status_vat, zastepowany, "status_vat", "status VAT")
        czestotliwosc_jpk = _bez_zmian(czestotliwosc_jpk, zastepowany, "czestotliwosc_jpk", "częstotliwość JPK")
        kod_urzedu_skarbowego = _bez_zmian(
            kod_urzedu_skarbowego, zastepowany, "kod_urzedu_skarbowego", "kod urzędu skarbowego"
        )
        if (
            zastepowany is not None
            and kod_urzedu_skarbowego != zastepowany.kod_urzedu_skarbowego
            and (not nazwa_urzedu or not adres_urzedu)
        ):
            # Nowy urząd nie dziedziczy nazwy i adresu starego: bez nich profil wskazywałby zły urząd.
            raise NieprawidloweDaneError(
                "Zmieniasz kod urzędu skarbowego. Podaj nazwę i adres nowego urzędu.", kod="podatki.profil"
            )
        nazwa_urzedu = _bez_zmian(nazwa_urzedu, zastepowany, "nazwa_urzedu", "nazwę urzędu")
        adres_urzedu = _bez_zmian(adres_urzedu, zastepowany, "adres_urzedu", "adres urzędu")
        powrot = (
            otwarty is not None
            and otwarty["czestotliwosc_jpk"] == "kwartalna"
            and czestotliwosc_jpk == "miesieczna"
            and otwarty["status_vat"] == "czynny"
            and status_vat == "czynny"
        )
        # Profil od 1 stycznia, który zmiana koryguje (`istniejacy`), wraca na miesięczne tak jak w `_popraw_wiersz`.
        powrot_istniejacego = (
            istniejacy is not None
            and istniejacy["czestotliwosc_jpk"] == "kwartalna"
            and czestotliwosc_jpk == "miesieczna"
            and istniejacy["status_vat"] == "czynny"
            and status_vat == "czynny"
        )
        if podstawa_przejscia is not None and not (powrot or powrot_istniejacego):
            raise NieprawidloweDaneError(
                "Podstawa przejścia dotyczy tylko powrotu z kwartalnych na miesięczne (art. 99 ust. 3c–5 "
                "ustawy o VAT); ta zmiana jej nie ma.", kod="podatki.profil"
            )
        # Brak wartości to „bez zmian”: bierze się z profilu, który zmiana zastępuje albo koryguje. Sposób wpłat
        # obowiązuje cały rok (art. 44 ust. 6c PIT, art. 21 ust. 1b ustawy o ryczałcie), więc zmiana urzędu w środku roku
        # nie może go po cichu przestawić na miesięczny.
        if zastepowany is not None:
            if nip_urzedu is None and not wyczysc_nip:
                nip_urzedu = zastepowany.nip_urzedu
            if wylaczenia_art113 is None and not wyczysc_wylaczenia_art113:
                wylaczenia_art113 = zastepowany.wylaczenia_art113
            # Metoda kasowa wymaga profilu kwartalnego czynnego (art. 99 ust. 2 ustawy o VAT), więc „tak” nie przechodzi
            # na profil miesięczny ani zwolniony. Przejęcie po cichu skasowałoby zapisaną odpowiedź, więc zmiana odmawia
            # i podatnik wpisuje odpowiedź jawnie.
            kwartalny_czynny = czestotliwosc_jpk == "kwartalna" and status_vat == "czynny"
            if metoda_kasowa is None and zastepowany.metoda_kasowa and not kwartalny_czynny:
                raise NieprawidloweDaneError(
                    "Metoda kasowa „tak” z zastępowanego profilu nie przechodzi na ten profil: działa tylko przy "
                    "czynnym VAT z kwartalnym JPK (art. 21 ust. 1 ustawy o VAT). Wpisz odpowiedź jawnie: "
                    "`--metoda-kasowa nie`.",
                    kod="podatki.profil.metoda_kasowa_zapisana",
                )
            if metoda_kasowa is None:
                metoda_kasowa = zastepowany.metoda_kasowa
        if otwarty is not None:
            if wplaty_ryczaltu is None and forma_opodatkowania == otwarty["forma_opodatkowania"]:
                wplaty_ryczaltu = otwarty["wplaty_ryczaltu"]
            if zaliczki_sposob is None and "ryczalt" not in (forma_opodatkowania, otwarty["forma_opodatkowania"]):
                zaliczki_sposob = otwarty["zaliczki_sposob"]
            if posrednik_art2pkt25b is None and otwarty["posrednik_art2pkt25b"] is not None:
                posrednik_art2pkt25b = bool(otwarty["posrednik_art2pkt25b"])
            # Odpowiedź o wcześniejszą działalność dotyczy osoby, nie formy, więc brak odpowiedzi w nowym profilu
            # zostawia tę z otwartego (jak pośrednik), zamiast po cichu wrócić do „brak odpowiedzi”.
            if wczesniejsza_dzialalnosc is None and otwarty["wczesniejsza_dzialalnosc"] is not None:
                wczesniejsza_dzialalnosc = bool(otwarty["wczesniejsza_dzialalnosc"])
            przed = otwarty["zaliczki_sposob"] or "miesieczne"
        wymagaj_odpowiedzi_art113(status_vat, wylaczenia_art113)
        if otwarty is not None:
            dzien_domkniecia = obowiazuje_od - timedelta(days=1)
            poczatek_otwartego = date.fromisoformat(otwarty["obowiazuje_od"])
            if dzien_domkniecia < poczatek_otwartego:
                if obowiazuje_od == poczatek_otwartego:
                    rada = (
                        "Zmiana od dnia początku tego profilu poprawia jego dane w miejscu: "
                        f"{_JAK_POPRAWIC_PROFIL}, z podstawą przejścia, jeśli dotyczy."
                    )
                else:
                    rada = (
                        "Popraw nie zmienia początku profilu, tylko jego dane, więc błędnej daty "
                        "nie naprawi: nowy profil zaplanuj od późniejszej daty."
                    )
                raise NieprawidloweDaneError(
                    f"Nowy profil od {obowiazuje_od.isoformat()} zaczynałby się przed "
                    f"albo w dniu rozpoczęcia bieżącego profilu "
                    f"({poczatek_otwartego.isoformat()}) — data początku nowego profilu "
                    f"musi być późniejsza. {rada}",
                    kod="podatki.profil",
                )
            _sprawdz_zmiane_formy_pit(
                poprzednia=otwarty["forma_opodatkowania"],
                nowa=forma_opodatkowania,
                obowiazuje_od=obowiazuje_od,
            )
            _sprawdz_przejscie_na_ryczalt(
                poprzednia=otwarty["forma_opodatkowania"],
                nowa=forma_opodatkowania,
                obowiazuje_od=obowiazuje_od,
                poczatek_otwartego=poczatek_otwartego,
                od_dzialalnosci=od_dzialalnosci,
            )
            if powrot:
                # Data w środku kwartału nie wchodzi z żadnej podstawy, więc odmowa o granicy kwartału idzie
                # przed odmową o czterech kwartałach. Pozostałe zmiany sprawdza `_wstaw` z oboma sąsiadami.
                kartoteka_vat.sprawdz_granice_zmiany_metody(
                    poprzedni_status=otwarty["status_vat"],
                    nowy_status=status_vat,
                    poprzednia=otwarty["czestotliwosc_jpk"],
                    nowa=czestotliwosc_jpk,
                    poprzednia_kasowa=otwarty["metoda_kasowa"],
                    nowa_kasowa=metoda_kasowa,
                    obowiazuje_od=obowiazuje_od,
                )
                _sprawdz_powrot_na_miesieczne(
                    conn,
                    poczatek_otwartego=poczatek_otwartego,
                    obowiazuje_od=obowiazuje_od,
                    metoda_kasowa_otwartego=bool(otwarty["metoda_kasowa"]),
                    podstawa=podstawa_przejscia,
                )
            conn.execute(
                "UPDATE profil_podatkowy SET obowiazuje_do = ? WHERE id = ?",
                (dzien_domkniecia.isoformat(), otwarty["id"]),
            )
            _sprawdz_zaliczki_uproszczone(
                conn,
                forma_przed=otwarty["forma_opodatkowania"],
                forma_po=forma_opodatkowania,
                sposob_przed=przed,
                sposob_po=zaliczki_sposob or "miesieczne",
                od=obowiazuje_od,
                do=date(obowiazuje_od.year, 12, 31),
                wykluczony_id=0,
            )
        # Forma zmienia się tylko wtedy, gdy zastępowany profil ma inną. Tylko wtedy wchodzą kontrole roku (P8): zmiana
        # urzędu na starej mieszanej formie nie może się o nie potknąć.
        zmieniany = otwarty if otwarty is not None else istniejacy
        poprzednia_forma = None if zmieniany is None else zmieniany["forma_opodatkowania"]
        forma_zmieniona = poprzednia_forma != forma_opodatkowania
        przejscie_od = (
            obowiazuje_od if (powrot or powrot_istniejacego) and podstawa_przejscia in PODSTAWY_OBOWIAZKOWE else None
        )
        if istniejacy is not None:
            # Profil zaczynający się 1 stycznia dostaje dane zmiany tak jak `popraw`, bez nowego wiersza.
            przed_x, po_x = _popraw_wiersz(
                conn,
                profil_id=istniejacy["id"],
                forma_opodatkowania=forma_opodatkowania,
                status_vat=status_vat,
                czestotliwosc_jpk=czestotliwosc_jpk,
                kod_urzedu_skarbowego=kod_urzedu_skarbowego,
                nazwa_urzedu=nazwa_urzedu,
                adres_urzedu=adres_urzedu,
                nip_urzedu=nip_urzedu,
                wyczysc_nip=wyczysc_nip,
                wylaczenia_art113=wylaczenia_art113,
                wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
                metoda_kasowa=metoda_kasowa,
                wplaty_ryczaltu=wplaty_ryczaltu,
                zaliczki_sposob=zaliczki_sposob,
                posrednik_art2pkt25b=posrednik_art2pkt25b,
                wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
                podstawa_przejscia=podstawa_przejscia,
            )
            _sprawdz_zaliczki_uproszczone(
                conn,
                forma_przed=przed_x.forma_opodatkowania,
                forma_po=forma_opodatkowania,
                sposob_przed=przed_x.zaliczki_sposob or "miesieczne",
                sposob_po=po_x.zaliczki_sposob or "miesieczne",
                od=obowiazuje_od,
                do=date(obowiazuje_od.year, 12, 31),
                wykluczony_id=po_x.id,
            )
            n = po_x.id
            zmienione_przed: tuple[ProfilPodatkowy, ...] = (_z_wiersza(istniejacy),)
        else:
            zmienione_przed = ()
            if otwarty is None and jan1 and od_dzialalnosci is not None and od_dzialalnosci > obowiazuje_od:
                # Profil od 1 stycznia przed dniem rozpoczęcia działalności nie istnieje, więc nie zakładamy go po cichu.
                raise NieprawidloweDaneError(
                    f"Profil od 1 stycznia {obowiazuje_od.year} zaczynałby się przed rozpoczęciem działalności "
                    f"({od_dzialalnosci.isoformat()}), a takiego profilu program nie zakłada. Profil pierwszego roku "
                    "zaczyna się od dnia rozpoczęcia działalności: jego formę popraw poleceniem `podatki profil popraw`.",
                    kod="podatki.profil.przed_dzialalnoscia",
                )
            koniec = None
            if otwarty is not None and otwarty["obowiazuje_do"] is not None:
                koniec = date.fromisoformat(otwarty["obowiazuje_do"])
            elif otwarty is None and jan1:
                nastepny = _pierwszy_profil_po(conn, obowiazuje_od)
                if nastepny is not None:
                    koniec = nastepny.obowiazuje_od - timedelta(days=1)
            wplaty_ryczaltu, zaliczki_sposob = _pola_zalezne_od_formy(
                poprzednia_forma, forma_opodatkowania, wplaty_ryczaltu or "miesieczna", zaliczki_sposob
            )
            n = _wstaw(
                conn,
                obowiazuje_od=obowiazuje_od,
                obowiazuje_do=koniec,
                forma_opodatkowania=forma_opodatkowania,
                status_vat=status_vat,
                czestotliwosc_jpk=czestotliwosc_jpk,
                kod_urzedu_skarbowego=kod_urzedu_skarbowego,
                nazwa_urzedu=nazwa_urzedu,
                adres_urzedu=adres_urzedu,
                nip_urzedu=nip_urzedu,
                wylaczenia_art113=wylaczenia_art113,
                metoda_kasowa=metoda_kasowa,
                wplaty_ryczaltu=wplaty_ryczaltu,
                zaliczki_sposob=zaliczki_sposob,
                posrednik_art2pkt25b=posrednik_art2pkt25b,
                wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
            )
            if otwarty is not None:
                # Nowy profil przejmuje ogon otwartego (albo zamkniętego z poprzedniego roku) od `obowiazuje_od`. Dane
                # ogona się zmieniają, więc sprawdza się je jak korektę: za okresy już złożone JPK albo PIT blokują zmianę.
                _sprawdz_zlozone_przed_zmiana(
                    conn,
                    przed=replace(_z_wiersza(otwarty), obowiazuje_od=obowiazuje_od),
                    po=_wczytaj(conn, n),
                    przejscie_od=przejscie_od,
                )
        if jan1 and forma_zmieniona and forma_opodatkowania in ("liniowy", "skala"):
            zmienione_przed += _ustaw_forme_roku(conn, rok=obowiazuje_od.year, forma=forma_opodatkowania, pomijany_id=n)
        if jan1 and forma_zmieniona and "ryczalt" in (poprzednia_forma, forma_opodatkowania):
            _sprawdz_rok_przy_zmianie_ryczaltu(conn, rok=obowiazuje_od.year, forma=forma_opodatkowania, pomijany_id=n)
        if forma_zmieniona:
            # Zmiana formy dotyczy każdego zmienionego profilu, więc kontrola roku idzie do najpóźniejszego końca z nich.
            konce = [_wczytaj(conn, n).obowiazuje_do, *(p.obowiazuje_do for p in zmienione_przed)]
            daty_koncow = [k for k in konce if k is not None]
            _sprawdz_jedna_forma_roku(
                conn,
                od=obowiazuje_od,
                do=max(daty_koncow) if len(daty_koncow) == len(konce) else None,
                forma=forma_opodatkowania,
                od_dzialalnosci=od_dzialalnosci,
            )
        po_stan = stan_profili(conn)
    pary = tuple(
        (przed, po_stan[id_])
        for id_, przed in przed_stan.items()
        if id_ in po_stan and po_stan[id_] != przed
    )
    return ZaplanowanaZmiana(
        profil=po_stan[n],
        nowy=n not in przed_stan,
        zastapiony=None if otwarty is None else przed_stan[otwarty["id"]],
        pary=pary,
    )


def zaplanuj_zmiane(
    conn: sqlite3.Connection,
    *,
    obowiazuje_od: date,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
    od_dzialalnosci: date | None = None,
) -> int:
    """Id profilu, który zmiana zakłada albo koryguje w miejscu. Pełny wynik, z listą zmienionych profili, daje
    `zaplanuj_zmiane_z_wynikiem`. Wołający, którym wystarcza id, zostają przy tej funkcji."""
    return zaplanuj_zmiane_z_wynikiem(
        conn,
        obowiazuje_od=obowiazuje_od,
        forma_opodatkowania=forma_opodatkowania,
        status_vat=status_vat,
        czestotliwosc_jpk=czestotliwosc_jpk,
        kod_urzedu_skarbowego=kod_urzedu_skarbowego,
        nazwa_urzedu=nazwa_urzedu,
        adres_urzedu=adres_urzedu,
        nip_urzedu=nip_urzedu,
        wyczysc_nip=wyczysc_nip,
        wylaczenia_art113=wylaczenia_art113,
        wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
        metoda_kasowa=metoda_kasowa,
        wplaty_ryczaltu=wplaty_ryczaltu,
        zaliczki_sposob=zaliczki_sposob,
        posrednik_art2pkt25b=posrednik_art2pkt25b,
        wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
        podstawa_przejscia=podstawa_przejscia,
        od_dzialalnosci=od_dzialalnosci,
    ).profil.id


def _wczytaj(conn: sqlite3.Connection, profil_id: int) -> ProfilPodatkowy:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM profil_podatkowy WHERE id = ?", (profil_id,)).fetchone()
    if wiersz is None:
        raise NieprawidloweDaneError(f"Nie ma profilu podatkowego nr {profil_id}.", kod="podatki.profil")
    return _z_wiersza(wiersz)


def _v7k_okresy_kwartalu(conn: sqlite3.Connection, dzien: date) -> tuple[str, ...]:
    """Okresy JPK_V7K (`RRRR-MM`) złożone w kwartale, w którym leży `dzien`, posortowane. Kwartalny plik nosi jeden
    z trzech miesięcy kwartału, więc liczy się cały kwartał, a nie dokładny miesiąc."""
    pierwszy = 3 * ((dzien.month - 1) // 3) + 1
    okresy = zlozenia_model.okresy_zlozone_warunkiem(
        conn, zlozenia_model.WARUNEK_JPK_V7K, od=f"{dzien.year}-{pierwszy:02d}", do=f"{dzien.year}-{pierwszy + 2:02d}"
    )
    return tuple(sorted(okresy))


def zlozony_okres_profilu(
    conn: sqlite3.Connection, profil: ProfilPodatkowy, *, przejscie_od: date | None = None
) -> str | None:
    """Pierwszy złożony plik, który zawiera dane profilu, albo `None`. Chodzi o JPK_V7M i JPK_V7K
    (okres miesięczny `RRRR-MM` w obrębie okresu profilu) oraz zeznania PIT-36L, PIT-36 i PIT-28
    (okres roczny `RRRR`): forma, status VAT, częstotliwość JPK i urząd wchodzą do tych plików.
    Złożenia odrzucone się nie liczą (`zlozenia.model.okresy_zlozone_warunkiem`).

    `przejscie_od` to dzień obowiązkowego przejścia z kwartalnych na miesięczne. JPK_V7K za kwartał tego dnia wtedy
    nie blokuje: za jego miesiące składa się JPK_V7M, a ostrzeżenie mówi o tym wołającemu (`ostrzezenia_przejscia_v7k`)."""
    od_miesiaca = f"{profil.obowiazuje_od:%Y-%m}"
    do_miesiaca = None if profil.obowiazuje_do is None else f"{profil.obowiazuje_do:%Y-%m}"
    for warunek, rodzaj in (
        (zlozenia_model.WARUNEK_JPK, "JPK_V7M"),
        (zlozenia_model.WARUNEK_JPK_V7K, "JPK_V7K"),
    ):
        okresy = zlozenia_model.okresy_zlozone_warunkiem(conn, warunek, od=od_miesiaca, do=do_miesiaca)
        if rodzaj == "JPK_V7K" and przejscie_od is not None:
            okresy = okresy - set(_v7k_okresy_kwartalu(conn, przejscie_od))
        if okresy:
            return f"{rodzaj} za {min(okresy)}"
    return zlozone_zeznanie_rocznego(conn, profil)


def zlozony_v7k_profilu(conn: sqlite3.Connection, profil: ProfilPodatkowy) -> bool:
    """Czy za okres profilu złożono JPK_V7K."""
    koniec = None if profil.obowiazuje_do is None else f"{profil.obowiazuje_do:%Y-%m}"
    return bool(
        zlozenia_model.okresy_zlozone_warunkiem(
            conn, zlozenia_model.WARUNEK_JPK_V7K, od=f"{profil.obowiazuje_od:%Y-%m}", do=koniec
        )
    )


def ostrzezenia_przejscia_v7k(conn: sqlite3.Connection, *, dzien: date, podstawa: str | None) -> tuple[str, ...]:
    """Ostrzeżenie, gdy obowiązkowe przejście z kwartalnych na miesięczne wchodzi od `dzien`, a JPK_V7K za kwartał tego
    dnia już złożono. Art. 99 ust. 3c pkt 1 ustawy o VAT: rozliczenie miesięczne zaczyna się od pierwszego miesiąca
    kwartału, więc za jego miesiące trzeba złożyć JPK_V7M. Program takiego pliku nie wysyła, tylko o tym mówi."""
    if podstawa not in PODSTAWY_OBOWIAZKOWE:
        return ()
    okresy = _v7k_okresy_kwartalu(conn, dzien)
    if not okresy:
        return ()
    return (
        f"Za kwartał, w którym miesięczne rozliczanie zaczyna się {dzien.isoformat()}, złożono już JPK_V7K za "
        f"{', '.join(okresy)}. Od tego dnia rozliczasz się miesięcznie (art. 99 ust. 3c pkt 1 ustawy o VAT), więc za "
        "miesiące tego kwartału trzeba złożyć JPK_V7M. Program tego pliku nie wysyła sam.",
    )


def zlozone_zeznanie_rocznego(conn: sqlite3.Connection, profil: ProfilPodatkowy) -> str | None:
    """Pierwsze złożone zeznanie roczne (PIT-36L, PIT-36, PIT-28) za lata profilu albo `None`. Forma wchodzi do tych
    zeznań, więc jej zmianę blokuje złożone zeznanie, nawet gdy JPK za te miesiące nie jest złożony."""
    od_roku = str(profil.obowiazuje_od.year)
    do_roku = None if profil.obowiazuje_do is None else str(profil.obowiazuje_do.year)
    for warunek, rodzaj in (
        (zlozenia_model.WARUNEK_PIT36L, "PIT-36L"),
        (zlozenia_model.WARUNEK_PIT36, "PIT-36"),
        (zlozenia_model.WARUNEK_PIT28, "PIT-28"),
    ):
        lata = zlozenia_model.okresy_zlozone_warunkiem(conn, warunek, od=od_roku, do=do_roku)
        if lata:
            return f"{rodzaj} za {min(lata)}"
    return None


def dra_do_korekty(conn: sqlite3.Connection, profil: ProfilPodatkowy) -> tuple[str, ...]:
    """Miesiące (`RRRR-MM`) w okresie profilu, za które złożono DRA, posortowane. Forma opodatkowania wchodzi
    do DRA (podstawa składki zdrowotnej), więc zmiana formy po złożeniu DRA wymaga korekty DRA za te miesiące.
    Złożenia odrzucone się nie liczą."""
    od_miesiaca = f"{profil.obowiazuje_od:%Y-%m}"
    do_miesiaca = None if profil.obowiazuje_do is None else f"{profil.obowiazuje_do:%Y-%m}"
    okresy = zlozenia_model.okresy_zlozone_warunkiem(
        conn, zlozenia_model.WARUNEK_DRA, od=od_miesiaca, do=do_miesiaca
    )
    return tuple(sorted(okresy))


def wymagaj_odpowiedzi_art113(status_vat: str, wylaczenia_art113: tuple[str, ...] | None) -> None:
    """Podatnik zwolniony musi odpowiedzieć, czy jego działalność jest wyłączona z art. 113 ust. 13.

    Pytanie dotyczy tylko zwolnienia: przy VAT czynnym przepis go nie wymaga, więc profil bez odpowiedzi zapisuje się
    bez zmian. Odmowa podaje, jak odpowiedzieć, a wiersze zapisane przed tą zmianą zostają bez odpowiedzi i działają dalej."""
    if status_vat == "zwolniony" and wylaczenia_art113 is None:
        raise NieprawidloweDaneError(
            "Status VAT „zwolniony” wymaga odpowiedzi, czy działalność jest wyłączona z art. 113 ust. 13 "
            "ustawy o VAT. Wpisz „brak”, gdy wyłączeń nie ma, albo rodzaje działalności po przecinku: "
            + ", ".join(WYLACZENIA_ART113_UST13) + ".",
            kod="podatki.profil.brak_odpowiedzi_art113",
        )


def _bez_zmian(
    wartosc: str | None, zapisany: ProfilPodatkowy | None, pole: str, opis: str
) -> str:
    """Brak wartości (`None`) w korekcie albo zmianie znaczy „bez zmian”: bierze się ją z zapisanego profilu
    (`pole`). Bez zapisanego profilu nie ma skąd jej wziąć, więc brak wartości to odmowa, a nie wartość domyślna."""
    if wartosc is not None:
        return wartosc
    if zapisany is None:
        raise NieprawidloweDaneError(
            f"Nie podano: {opis}. Nie ma zapisanego profilu, z którego by ją wziąć; załóż profil poleceniem "
            "`podatki profil zapisz`, który podaje wszystkie pola.",
            kod="podatki.profil",
        )
    return str(getattr(zapisany, pole))


def _popraw_wiersz(
    conn: sqlite3.Connection,
    *,
    profil_id: int,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
) -> tuple[ProfilPodatkowy, ProfilPodatkowy]:
    """Korekta błędnie wpisanego profilu W MIEJSCU: ten sam wiersz, ten sam okres obowiązywania.
    Zwraca (przed, po), żeby wołający wpisał oba stany do dziennika.

    Brak wartości (`None`) zostawia zapisaną: forma, status VAT, częstotliwość JPK, dane urzędu, pusty NIP, brak
    `wylaczenia_art113`, brak `metoda_kasowa` i brak
    `wplaty_ryczaltu`, `zaliczki_sposob`, `posrednik_art2pkt25b`, `wczesniejsza_dzialalnosc`. Wyczyszczenie NIP i odpowiedzi o wyłączenia
    to osobne, jawne flagi `wyczysc_*`. Metodę kasową przyjmuje się tylko wtedy, gdy zapisanej jeszcze nie ma;
    jej zmianę robi wyłącznie `ustaw_metode_kasowa`. Sprawdza ją razem z nowymi wartościami: zmiana na
    miesięczny JPK przy odpowiedzi „tak” jest odmową.

    Odmawia, gdy za okres profilu złożono plik z danymi, które korekta zmienia (`_sprawdz_zlozone_przed_zmiana`):
    złożony plik zostaje, a jego liczb program nie przelicza po cichu. Zmiana samej formy liniowy↔skala albo samego
    sposobu zaliczek blokuje tylko złożone zeznanie roczne, bo te pola nie wchodzą do JPK_V7. Odpowiedź o wcześniejszej działalności nie wchodzi
    do żadnego złożonego pliku, więc korekta, która zmienia tylko ją, przechodzi także po złożeniu.
    Nie sprawdza roku jako całości: to robi `popraw` i `zaplanuj_zmiane` po zapisie (`_sprawdz_jedna_forma_roku`).

    Zgodność sposobu zaliczek uproszczonych z pozostałymi profilami roku nie odmawia korekty: zapisany stan i tak
    może się z nimi rozjechać, więc wołający pyta `sprzeczne_z_profilem` i ostrzega."""
    with transakcja(conn):
        przed = _wczytaj(conn, profil_id)
        forma_opodatkowania = _bez_zmian(forma_opodatkowania, przed, "forma_opodatkowania", "formę opodatkowania")
        status_vat = _bez_zmian(status_vat, przed, "status_vat", "status VAT")
        czestotliwosc_jpk = _bez_zmian(czestotliwosc_jpk, przed, "czestotliwosc_jpk", "częstotliwość JPK")
        kod_urzedu_skarbowego = _bez_zmian(
            kod_urzedu_skarbowego, przed, "kod_urzedu_skarbowego", "kod urzędu skarbowego"
        )
        if kod_urzedu_skarbowego != przed.kod_urzedu_skarbowego and (not nazwa_urzedu or not adres_urzedu):
            # Ten sam warunek co przy zmianie planowanej: nowy urząd nie dziedziczy nazwy i adresu starego.
            raise NieprawidloweDaneError(
                "Zmieniasz kod urzędu skarbowego. Podaj nazwę i adres nowego urzędu.", kod="podatki.profil"
            )
        nazwa_urzedu = _bez_zmian(nazwa_urzedu, przed, "nazwa_urzedu", "nazwę urzędu")
        adres_urzedu = _bez_zmian(adres_urzedu, przed, "adres_urzedu", "adres urzędu")
        nip = (nip_urzedu or "").strip() or None
        if wyczysc_nip and nip is not None:
            raise NieprawidloweDaneError(
                "Podano NIP urzędu i zarazem wskazano jego wyczyszczenie. Wybierz jedno.",
                kod="podatki.profil.nip_sprzeczny",
            )
        nowy_nip = None if wyczysc_nip else (nip or przed.nip_urzedu)
        if wyczysc_wylaczenia_art113 and wylaczenia_art113 is not None:
            raise NieprawidloweDaneError(
                "Podano odpowiedź o wyłączenia z art. 113 ust. 13 i zarazem wskazano jej wyczyszczenie. Wybierz jedno.",
                kod="podatki.profil.wylaczenia_sprzeczne",
            )
        if wyczysc_wylaczenia_art113:
            nowe_wylaczenia = None
        else:
            nowe_wylaczenia = przed.wylaczenia_art113 if wylaczenia_art113 is None else wylaczenia_art113
        if metoda_kasowa is not None and przed.metoda_kasowa is not None and metoda_kasowa != przed.metoda_kasowa:
            raise NieprawidloweDaneError(
                "Metoda kasowa jest już zapisana i korekta jej nie zmienia. Zmienia ją wyłącznie "
                "`podatki profil ustaw-metode-kasowa`.",
                kod="podatki.profil.metoda_kasowa_zapisana",
            )
        nowa_metoda = przed.metoda_kasowa if metoda_kasowa is None else metoda_kasowa
        if podstawa_przejscia is not None and podstawa_przejscia not in PODSTAWY_POWROTU_NA_MIESIECZNE:
            raise NieprawidloweDaneError(
                f"Nieznana podstawa przejścia „{podstawa_przejscia}”. Dopuszczalne: "
                f"{', '.join(PODSTAWY_POWROTU_NA_MIESIECZNE)}.", kod="podatki.profil"
            )
        powrot = (
            przed.czestotliwosc_jpk == "kwartalna"
            and czestotliwosc_jpk == "miesieczna"
            and przed.status_vat == "czynny"
            and status_vat == "czynny"
            and not nowa_metoda
        )
        if podstawa_przejscia is not None and not powrot:
            raise NieprawidloweDaneError(
                "Podstawa przejścia dotyczy tylko powrotu z kwartalnych na miesięczne (art. 99 ust. 3c–5 "
                "ustawy o VAT); ta korekta jej nie ma.", kod="podatki.profil"
            )
        if powrot and (
            _poczatek_serii_kwartalnej(conn, przed.obowiazuje_od) < przed.obowiazuje_od
            or zlozony_v7k_profilu(conn, przed)
        ):
            # Reguła czterech kwartałów (art. 99 ust. 4 ustawy o VAT) dotyczy podatnika, który rozliczał się kwartalnie:
            # przed profilem jest profil kwartalny albo za jego okres złożono JPK_V7K. Bez tego kwartalne to pomyłka
            # we wpisie, a nie powrót.
            _sprawdz_powrot_na_miesieczne(
                conn,
                poczatek_otwartego=przed.obowiazuje_od,
                obowiazuje_od=przed.obowiazuje_od,
                metoda_kasowa_otwartego=False,
                podstawa=podstawa_przejscia,
            )
        wplaty = przed.wplaty_ryczaltu if wplaty_ryczaltu is None else wplaty_ryczaltu
        zaliczki = przed.zaliczki_sposob if zaliczki_sposob is None else zaliczki_sposob
        wplaty, zaliczki = _pola_zalezne_od_formy(przed.forma_opodatkowania, forma_opodatkowania, wplaty, zaliczki)
        posrednik = przed.posrednik_art2pkt25b if posrednik_art2pkt25b is None else posrednik_art2pkt25b
        wczesniejsza = (
            przed.wczesniejsza_dzialalnosc if wczesniejsza_dzialalnosc is None else wczesniejsza_dzialalnosc
        )
        po_zmianie_pol = replace(
            przed,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego.strip(),
            nazwa_urzedu=nazwa_urzedu.strip(),
            adres_urzedu=adres_urzedu.strip(),
            nip_urzedu=nowy_nip,
            wylaczenia_art113=None if nowe_wylaczenia is None else tuple(sorted(set(nowe_wylaczenia))),
            metoda_kasowa=nowa_metoda,
            wplaty_ryczaltu=wplaty,
            zaliczki_sposob=zaliczki,
            posrednik_art2pkt25b=posrednik,
        )
        # Korekta, która zmienia tylko odpowiedź o wcześniejszej działalności, nie rusza żadnego innego pola. Wiersz
        # sprzed tej odpowiedzi może mieć puste wyłączenia art. 113 albo metodę kasową, których korekta nie zmienia,
        # więc ich brak nie blokuje zapisu samej odpowiedzi. Każda inna zmiana sprawdza cały profil jak dotąd.
        tylko_odpowiedz = wczesniejsza != przed.wczesniejsza_dzialalnosc and po_zmianie_pol == przed
        if not tylko_odpowiedz:
            wymagaj_odpowiedzi_art113(status_vat, nowe_wylaczenia)
            _sprawdz_pola(
                forma_opodatkowania=forma_opodatkowania,
                status_vat=status_vat,
                czestotliwosc_jpk=czestotliwosc_jpk,
                kod_urzedu_skarbowego=kod_urzedu_skarbowego,
                nazwa_urzedu=nazwa_urzedu,
                adres_urzedu=adres_urzedu,
                metoda_kasowa=nowa_metoda,
                wylaczenia_art113=nowe_wylaczenia,
                wplaty_ryczaltu=wplaty,
                zaliczki_sposob=zaliczki,
            )
        _sprawdz_granice_sasiadow(
            conn,
            obowiazuje_od=przed.obowiazuje_od,
            obowiazuje_do=przed.obowiazuje_do,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            metoda_kasowa=nowa_metoda,
            wykluczony_id=profil_id,
        )
        conn.execute(
            "UPDATE profil_podatkowy SET forma_opodatkowania = ?, status_vat = ?, czestotliwosc_jpk = ?, "
            "kod_urzedu_skarbowego = ?, nazwa_urzedu = ?, adres_urzedu = ?, nip_urzedu = ?, "
            "wylaczenia_art113 = ?, metoda_kasowa = ?, wplaty_ryczaltu = ?, zaliczki_sposob = ?, posrednik_art2pkt25b = ?, "
            "wczesniejsza_dzialalnosc = ? WHERE id = ?",
            (
                forma_opodatkowania,
                status_vat,
                czestotliwosc_jpk,
                kod_urzedu_skarbowego.strip(),
                nazwa_urzedu.strip(),
                adres_urzedu.strip(),
                nowy_nip,
                None if nowe_wylaczenia is None else ",".join(sorted(set(nowe_wylaczenia))),
                None if nowa_metoda is None else int(nowa_metoda),
                wplaty,
                zaliczki,
                None if posrednik is None else int(posrednik),
                None if wczesniejsza is None else int(wczesniejsza),
                profil_id,
            ),
        )
        po = _wczytaj(conn, profil_id)
        _sprawdz_zlozone_przed_zmiana(
            conn,
            przed=przed,
            po=po,
            przejscie_od=przed.obowiazuje_od if powrot and podstawa_przejscia in PODSTAWY_OBOWIAZKOWE else None,
        )
    return przed, po


def popraw(
    conn: sqlite3.Connection,
    *,
    profil_id: int,
    forma_opodatkowania: str | None,
    status_vat: str | None,
    czestotliwosc_jpk: str | None,
    kod_urzedu_skarbowego: str | None,
    nazwa_urzedu: str | None,
    adres_urzedu: str | None,
    nip_urzedu: str | None = None,
    wyczysc_nip: bool = False,
    wylaczenia_art113: tuple[str, ...] | None = None,
    wyczysc_wylaczenia_art113: bool = False,
    metoda_kasowa: bool | None = None,
    wplaty_ryczaltu: str | None = None,
    zaliczki_sposob: str | None = None,
    posrednik_art2pkt25b: bool | None = None,
    wczesniejsza_dzialalnosc: bool | None = None,
    podstawa_przejscia: str | None = None,
    od_dzialalnosci: date | None = None,
) -> tuple[ProfilPodatkowy, ProfilPodatkowy]:
    """Korekta profilu w miejscu (`_popraw_wiersz`). Gdy zmienia formę, sprawdza też rok: po korekcie każdy rok objęty
    profilem ma jedną formę liniowy albo skala. Odmowa cofa całą korektę."""
    with transakcja(conn):
        przed, po = _popraw_wiersz(
            conn,
            profil_id=profil_id,
            forma_opodatkowania=forma_opodatkowania,
            status_vat=status_vat,
            czestotliwosc_jpk=czestotliwosc_jpk,
            kod_urzedu_skarbowego=kod_urzedu_skarbowego,
            nazwa_urzedu=nazwa_urzedu,
            adres_urzedu=adres_urzedu,
            nip_urzedu=nip_urzedu,
            wyczysc_nip=wyczysc_nip,
            wylaczenia_art113=wylaczenia_art113,
            wyczysc_wylaczenia_art113=wyczysc_wylaczenia_art113,
            metoda_kasowa=metoda_kasowa,
            wplaty_ryczaltu=wplaty_ryczaltu,
            zaliczki_sposob=zaliczki_sposob,
            posrednik_art2pkt25b=posrednik_art2pkt25b,
            wczesniejsza_dzialalnosc=wczesniejsza_dzialalnosc,
            podstawa_przejscia=podstawa_przejscia,
        )
        if przed.forma_opodatkowania != po.forma_opodatkowania:
            poprzedni = _profil_obejmujacy(conn, po.obowiazuje_od - timedelta(days=1), po.id)
            if poprzedni is not None:
                _sprawdz_przejscie_na_ryczalt(
                    poprzednia=poprzedni.forma_opodatkowania,
                    nowa=po.forma_opodatkowania,
                    obowiazuje_od=po.obowiazuje_od,
                    poczatek_otwartego=poprzedni.obowiazuje_od,
                    od_dzialalnosci=od_dzialalnosci,
                )
            if po.obowiazuje_do is not None:
                nastepny = _profil_obejmujacy(conn, po.obowiazuje_do + timedelta(days=1), po.id)
                if nastepny is not None:
                    _sprawdz_przejscie_na_ryczalt(
                        poprzednia=po.forma_opodatkowania,
                        nowa=nastepny.forma_opodatkowania,
                        obowiazuje_od=nastepny.obowiazuje_od,
                        poczatek_otwartego=po.obowiazuje_od,
                        od_dzialalnosci=od_dzialalnosci,
                    )
            _ustaw_forme_roku_rozpoczecia(conn, po=po, od_dzialalnosci=od_dzialalnosci)
            _sprawdz_jedna_forma_roku(
                conn,
                od=po.obowiazuje_od,
                do=po.obowiazuje_do,
                forma=po.forma_opodatkowania,
                od_dzialalnosci=od_dzialalnosci,
            )
    return przed, po


def _ustaw_forme_roku_rozpoczecia(
    conn: sqlite3.Connection, *, po: ProfilPodatkowy, od_dzialalnosci: date | None
) -> None:
    """Rok, w którym działalność zaczęła się w środku roku, nie zaczyna się 1 stycznia, więc zmiany od 1 stycznia dla niego
    nie ma. Gdy `popraw` zmienia liniowy na skalę albo odwrotnie w takim roku, forma obowiązuje cały rok: każdy
    nieryczałtowy profil tego roku dostaje nową formę, jak przy zmianie od 1 stycznia (`_ustaw_forme_roku`). Ten sam lock:
    złożony plik za okres profilu odmawia i cofa korektę. Ryczałt i kolejne lata zostają bez zmian."""
    if od_dzialalnosci is None or od_dzialalnosci == date(od_dzialalnosci.year, 1, 1):
        return
    if po.forma_opodatkowania not in ("liniowy", "skala"):
        return
    rok = od_dzialalnosci.year
    if po.obowiazuje_od.year > rok or (po.obowiazuje_do is not None and po.obowiazuje_do.year < rok):
        return
    _ustaw_forme_roku(conn, rok=rok, forma=po.forma_opodatkowania, pomijany_id=po.id)


def zmienione_profile(
    conn: sqlite3.Connection, przed_stan: dict[int, ProfilPodatkowy], *, pomijany_id: int
) -> tuple[tuple[ProfilPodatkowy, ProfilPodatkowy], ...]:
    """Pary (przed, po) profili, które korekta przestawiła poza wskazanym `pomijany_id` (np. forma całego roku przez
    `_ustaw_forme_roku`). Stan przed bierze się z `stan_profili` sprzed korekty."""
    po_stan = stan_profili(conn)
    return tuple(
        (przed, po_stan[id_])
        for id_, przed in przed_stan.items()
        if id_ != pomijany_id and id_ in po_stan and po_stan[id_] != przed
    )


def _tylko_forma(przed: ProfilPodatkowy, po: ProfilPodatkowy) -> bool:
    """Czy zmiana rusza tylko formę opodatkowania. Forma nie wchodzi do JPK_V7, więc blokuje ją wyłącznie złożone
    zeznanie roczne (`zlozone_zeznanie_rocznego`). Pola zależne od formy (`wplaty_ryczaltu` przy ryczałcie, `zaliczki_sposob`
    przy PIT) idą razem z nią i nie są osobną zmianą danych."""
    if przed.forma_opodatkowania == po.forma_opodatkowania:
        return False
    zalezne = replace(
        przed,
        forma_opodatkowania=po.forma_opodatkowania,
        id=po.id,
        wplaty_ryczaltu=po.wplaty_ryczaltu,
        zaliczki_sposob=po.zaliczki_sposob,
    )
    return zalezne == po


def _tylko_zaliczki(przed: ProfilPodatkowy, po: ProfilPodatkowy) -> bool:
    """Czy zmiana rusza tylko sposób zaliczek PIT (art. 44 ustawy o PIT). Ten sposób nie wchodzi do JPK_V7, więc
    blokuje go wyłącznie złożone zeznanie roczne za lata profilu, tak jak formę. Każde inne pole wraca do pełnego
    sprawdzenia."""
    if przed.zaliczki_sposob == po.zaliczki_sposob:
        return False
    return replace(przed, id=po.id, zaliczki_sposob=po.zaliczki_sposob) == po


def _sprawdz_zlozone_przed_zmiana(
    conn: sqlite3.Connection, *, przed: ProfilPodatkowy, po: ProfilPodatkowy, przejscie_od: date | None = None
) -> None:
    """Odmowa zmiany profilu, za którego okres złożono już plik z jego danymi. Zmiana samej formy albo samego sposobu
    zaliczek blokuje tylko złożone zeznanie roczne; każda inna zmiana (status VAT, częstotliwość, urząd, pozostałe
    dane) blokuje też JPK.
    `przejscie_od` to obowiązkowe przejście na miesięczne: JPK_V7K za kwartał tego dnia wtedy nie odmawia (`zlozony_okres_profilu`).
    Odpowiedź o wcześniejszej działalności nie wchodzi do żadnego złożonego pliku, więc jej zmiana się nie liczy.
    Wołający sprawdza to po zapisie, więc odmowa cofa zmianę."""
    po = replace(po, wczesniejsza_dzialalnosc=przed.wczesniejsza_dzialalnosc)
    if po == przed:
        return
    if _tylko_forma(przed, po) or _tylko_zaliczki(przed, po):
        zlozony = zlozone_zeznanie_rocznego(conn, przed)
    else:
        zlozony = zlozony_okres_profilu(conn, przed, przejscie_od=przejscie_od)
    if zlozony is not None:
        raise PodatkiError(
            f"Profil nr {przed.id} nie może się zmienić: za jego okres jest już złożony {zlozony}. "
            "Złożony plik zostaje bez zmian, więc poprawka nie przeliczy jego liczb. "
            "Zmianę od kolejnego okresu wpisz poleceniem `podatki profil zaplanuj-zmiane`.",
            kod="podatki.profil.okres_zlozony",
        )


def _sprawdz_jedna_forma_roku(
    conn: sqlite3.Connection, *, od: date, do: date | None, forma: str, od_dzialalnosci: date | None = None
) -> None:
    """Każdy rok, który obejmuje zmieniony okres (od `od` do `do`, otwarty gdy `None`), ma jedną formę PIT: liniowy
    albo skala we wszystkich nieryczałtowych profilach tego roku (art. 9a ustawy o PIT). Ryczałt się nie wlicza,
    bo zmiana z ryczałtu w trakcie roku jest dozwolona. Rok zaczynający się od rozpoczęcia działalności nie ma 1 stycznia,
    więc odmowa wskazuje korektę profilu, a nie datę sprzed działalności."""
    ostatni_rok = od.year if do is None else do.year
    for rok in range(od.year, ostatni_rok + 1):
        profile = _nieryczaltowe_w_latach(conn, od=date(rok, 1, 1), do=date(rok, 12, 31), wykluczony_id=0)
        formy = {p.forma_opodatkowania for p in profile}
        if len(formy) < 2:
            continue
        opisy = "; ".join(f"{opis_profilu(p)}, forma {p.forma_opodatkowania}" for p in profile)
        poczatek_roku = date(rok, 1, 1) if od_dzialalnosci is None else max(date(rok, 1, 1), od_dzialalnosci)
        if poczatek_roku == date(rok, 1, 1):
            wskazowka = (
                "Forma obowiązuje w całym roku, więc program nie zmienia jej w środku roku. Zmianę wpisz od 1 stycznia "
                f"tego roku: `podatki profil zaplanuj-zmiane --od {rok}-01-01 --forma-opodatkowania {forma}` "
                "z pozostałymi danymi profilu, którego dotyczy zmiana."
            )
        else:
            wskazowka = (
                f"Rok {rok} zaczyna się od rozpoczęcia działalności ({poczatek_roku.isoformat()}), więc zmiany od 1 stycznia "
                "nie ma. Popraw poleceniem `podatki profil popraw` profil z inną formą, żeby zgadzał się z pozostałymi."
            )
        raise NieprawidloweDaneError(
            f"Rok {rok} miałby dwie formy PIT ({', '.join(sorted(formy))}): {opisy}. " + wskazowka,
            kod="podatki.profil.jedna_forma_roku",
        )


def _ustaw_forme_roku(
    conn: sqlite3.Connection, *, rok: int, forma: str, pomijany_id: int
) -> tuple[ProfilPodatkowy, ...]:
    """Zmiana formy od 1 stycznia obejmuje cały rok: każdy nieryczałtowy profil, który rok obejmuje, dostaje nową formę.
    Pozostałe dane i daty zostają. Złożony plik za okres profilu blokuje zmianę tak samo jak w `popraw`.
    Zwraca profile sprzed zmiany, żeby wołający sprawdził rok do najpóźniejszego końca zmienionych profili."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM profil_podatkowy WHERE id != ? AND forma_opodatkowania IN ('liniowy', 'skala') "
        "AND forma_opodatkowania != ? AND obowiazuje_od <= ? AND COALESCE(obowiazuje_do, '9999-12-31') >= ?",
        (pomijany_id, forma, date(rok, 12, 31).isoformat(), date(rok, 1, 1).isoformat()),
    ).fetchall()
    zmienione: list[ProfilPodatkowy] = []
    for wiersz in wiersze:
        przed = _z_wiersza(wiersz)
        _sprawdz_zlozone_przed_zmiana(conn, przed=przed, po=replace(przed, forma_opodatkowania=forma))
        conn.execute("UPDATE profil_podatkowy SET forma_opodatkowania = ? WHERE id = ?", (forma, przed.id))
        zmienione.append(przed)
    return tuple(zmienione)


def _profile_w_roku(conn: sqlite3.Connection, rok: int, wykluczony_id: int) -> tuple[ProfilPodatkowy, ...]:
    """Wszystkie profile, także ryczałtowe, obejmujące rok `rok`, bez `wykluczony_id`, po początku."""
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM profil_podatkowy WHERE id != ? AND obowiazuje_od <= ? "
        "AND COALESCE(obowiazuje_do, '9999-12-31') >= ? ORDER BY obowiazuje_od",
        (wykluczony_id, date(rok, 12, 31).isoformat(), date(rok, 1, 1).isoformat()),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def _sprawdz_rok_przy_zmianie_ryczaltu(conn: sqlite3.Connection, *, rok: int, forma: str, pomijany_id: int) -> None:
    """Zmiana formy od 1 stycznia na ryczałt albo z ryczałtu obejmuje cały rok, a `_ustaw_forme_roku` zmienia tylko liniowy
    i skalę. Profil roku z formą inną niż nowa zostawiłby dwie formy, więc odmowa wymienia te profile."""
    niezgodne = [p for p in _profile_w_roku(conn, rok, pomijany_id) if p.forma_opodatkowania != forma]
    if not niezgodne:
        return
    opisy = "; ".join(f"{opis_profilu(p)}, forma {p.forma_opodatkowania}" for p in niezgodne)
    raise NieprawidloweDaneError(
        f"Zmiana formy na {forma} od 1 stycznia {rok} obejmuje cały rok, a program nie zmienia sam profili o innej formie. "
        f"Do zmiany w tym roku: {opisy}. Popraw ich formę poleceniem `podatki profil popraw` i powtórz zmianę.",
        kod="podatki.profil.zmiana_ryczaltu_w_roku",
    )


def _profil_domykany(conn: sqlite3.Connection, obowiazuje_od: date) -> sqlite3.Row | None:
    """Profil, który zaplanowana zmiana zamyka dniem przed `obowiazuje_od`. Zwykle to otwarty profil. Od 1 stycznia
    także zamknięty profil, który obejmuje ten dzień: profil z poprzedniego roku, którego koniec przypada w roku zmiany
    albo później."""
    conn.row_factory = sqlite3.Row
    if obowiazuje_od.month == 1 and obowiazuje_od.day == 1:
        return conn.execute(
            "SELECT * FROM profil_podatkowy WHERE obowiazuje_od < ? AND COALESCE(obowiazuje_do, '9999-12-31') >= ?",
            (obowiazuje_od.isoformat(), obowiazuje_od.isoformat()),
        ).fetchone()
    return conn.execute("SELECT * FROM profil_podatkowy WHERE obowiazuje_do IS NULL").fetchone()


def _profil_od_dnia(conn: sqlite3.Connection, dzien: date) -> sqlite3.Row | None:
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM profil_podatkowy WHERE obowiazuje_od = ?", (dzien.isoformat(),)).fetchone()


def _pierwszy_profil_po(conn: sqlite3.Connection, dzien: date) -> ProfilPodatkowy | None:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM profil_podatkowy WHERE obowiazuje_od > ? ORDER BY obowiazuje_od LIMIT 1", (dzien.isoformat(),)
    ).fetchone()
    return None if wiersz is None else _z_wiersza(wiersz)


def pola_do_dziennika(profil: ProfilPodatkowy) -> dict[str, object]:
    """Stan profilu w postaci, którą dziennik zapisuje jako `dane_przed`/`dane_po` (JSON)."""
    return {
        "obowiazuje_od": profil.obowiazuje_od.isoformat(),
        "obowiazuje_do": None if profil.obowiazuje_do is None else profil.obowiazuje_do.isoformat(),
        "forma_opodatkowania": profil.forma_opodatkowania,
        "status_vat": profil.status_vat,
        "czestotliwosc_jpk": profil.czestotliwosc_jpk,
        "kod_urzedu_skarbowego": profil.kod_urzedu_skarbowego,
        "nazwa_urzedu": profil.nazwa_urzedu,
        "adres_urzedu": profil.adres_urzedu,
        "nip_urzedu": profil.nip_urzedu,
        "wylaczenia_art113": None if profil.wylaczenia_art113 is None else list(profil.wylaczenia_art113),
        "metoda_kasowa": profil.metoda_kasowa,
        "wplaty_ryczaltu": profil.wplaty_ryczaltu,
        "zaliczki_sposob": profil.zaliczki_sposob,
        "posrednik_art2pkt25b": profil.posrednik_art2pkt25b,
        "wczesniejsza_dzialalnosc": profil.wczesniejsza_dzialalnosc,
    }


#: Odmowa przy metodzie kasowej „tak” w profilu miesięcznym: art. 21 ust. 1 i art. 99 ust. 2
#: ustawy o VAT, t.j. Dz.U. 2026 poz. 1263. Mały podatnik na metodzie kasowej składa
#: deklaracje kwartalne, więc odpowiedź „tak” wymaga profilu kwartalnego.
TEKST_METODA_KASOWA_TAK = (
    "Metoda kasowa (art. 21 ust. 1 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263) wymaga rozliczania "
    "kwartalnego: mały podatnik na tej metodzie składa deklaracje kwartalne (art. 99 ust. 2). "
    "Profil miesięczny nie może mieć odpowiedzi „tak”: ustaw profil kwartalny albo odpowiedz „nie”."
)
#: Ta sama odmowa dla spółki: jej odpowiedzi są w kartotece statusu VAT, a nie w profilu.
TEKST_METODA_KASOWA_TAK_SPOLKI = (
    "Metoda kasowa (art. 21 ust. 1 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263) wymaga rozliczania "
    "kwartalnego: mały podatnik na tej metodzie składa deklaracje kwartalne (art. 99 ust. 2). "
    "Podaj --czestotliwosc-jpk kwartalna albo --metoda-kasowa nie."
)


def sprawdz_metode_kasowa_profilu(
    *, status_vat: str, czestotliwosc_jpk: str, metoda_kasowa: bool | None
) -> None:
    """Odpowiedź o metodzie kasowej (art. 21 ust. 1 ustawy o VAT) jest potrzebna tylko czynnemu
    podatnikowi z kwartalnym JPK: mały podatnik na metodzie kasowej składa deklaracje kwartalne
    (art. 99 ust. 2), więc profil miesięczny jej nie zna i nie wymaga jej. Kwartalny bez
    odpowiedzi to zatrzymanie z poleceniem wpisu; „tak” przy miesięcznym jest sprzeczne."""
    if status_vat != "czynny":
        return
    if czestotliwosc_jpk == "kwartalna" and metoda_kasowa is None:
        raise NieprawidloweDaneError(
            "Profil kwartalny wymaga odpowiedzi o metodę kasową (art. 21 ust. 1 ustawy o VAT): "
            "podaj --metoda-kasowa tak albo nie.",
            kod="podatki.profil",
        )
    if czestotliwosc_jpk == "miesieczna" and metoda_kasowa is True:
        raise NieprawidloweDaneError(TEKST_METODA_KASOWA_TAK, kod="podatki.profil")


def etykieta_metody_kasowej(metoda: bool | None) -> str:
    """Napis pola „metoda kasowa” na ekranach i w CLI: `None` to brak odpowiedzi, nie „nie”."""
    if metoda is None:
        return "brak odpowiedzi"
    return "tak" if metoda else "nie"


def komunikat_metody_kasowej(conn: sqlite3.Connection, metoda: bool | None) -> str | None:
    """Zdanie odmowy dla `metoda_kasowa_w_dniach`; `None`, gdy metoda nie blokuje. Brak odpowiedzi z kartoteki
    spółki wskazuje wpis `vat-spolki popraw` i ekran „VAT i JPK”, bo spółka nie ma profilu podatkowego."""
    if metoda is True:
        return TEKST_METODA_KASOWA_TAK_SPOLKI if kartoteka_vat.z_kartoteki_spolki(conn) else TEKST_METODA_KASOWA_TAK
    if metoda is None and kartoteka_vat.z_kartoteki_spolki(conn):
        return (
            "Nie wiadomo, czy podatnik rozlicza się metodą kasową (art. 21 ust. 1 ustawy o VAT): "
            "kartoteka statusu VAT spółki nie ma tej odpowiedzi. Wpisz ją poleceniem "
            "`vat-spolki popraw --od <początek wpisu> --status-vat czynny --podstawa <podstawa> "
            "--czestotliwosc-jpk miesieczna|kwartalna --metoda-kasowa tak|nie --powod <powód>` "
            "albo na ekranie „VAT i JPK”."
        )
    if metoda is None:
        return (
            "Nie wiadomo, czy podatnik rozlicza się metodą kasową (art. 21 ust. 1 ustawy o VAT): "
            "profil podatkowy nie ma tej odpowiedzi. Wpisz ją poleceniem "
            "`podatki profil ustaw-metode-kasowa --id <nr profilu> --metoda-kasowa tak|nie` "
            "albo na ekranie „Profile podatkowe”."
        )
    return None


def metoda_kasowa_w_dniach(conn: sqlite3.Connection, dni: Iterable[date]) -> bool | None:
    """Metoda kasowa podatnika w dniach `dni`, tylko dla dni czynnego VAT: `True`,
    gdy któryś dzień jest na metodzie kasowej; `None`, gdy któryś dzień nie ma
    odpowiedzi (brak profilu albo pole puste) — program nie zgaduje, ani `True`,
    ani `False`; `False`, gdy wszystkie dni czynne są na zwykłej metodzie albo
    żaden dzień nie jest czynny.

    Dzień bez żadnego profilu nie ma pola do odpowiedzi, więc tu nie blokuje; jego status
    VAT rozstrzyga ścieżka z `config.toml`, a brak metody JPK daje odmowę w bramce JPK.

    `True` ma pierwszeństwo przed `None`: taki okres i tak jest odmawiany jako
    „tak” (art. 21 ust. 1 ustawy o VAT), a komunikat rozróżnia oba przypadki.

    Czyta kartotekę VAT (`status_vat.na_dzien`), czyli profil JDG albo kartotekę spółki."""
    wynik: bool | None = False
    for dzien in dni:
        okres = kartoteka_vat.na_dzien(conn, dzien)
        if okres is None or okres.status_vat != "czynny":
            continue
        if okres.czestotliwosc_jpk is None:
            # Brak częstotliwości (stary wiersz spółki) to brak odpowiedzi: nie wiadomo, czy metoda
            # blokuje, więc nie wolno zgadywać „nie”.
            if wynik is False:
                wynik = None
            continue
        if okres.czestotliwosc_jpk == "miesieczna":
            # „tak” przy miesięcznym jest sprzeczne z art. 99 ust. 2; brak odpowiedzi tu nie
            # blokuje, bo profil miesięczny odpowiedzi nie wymaga.
            if okres.metoda_kasowa is True:
                return True
            continue
        if okres.metoda_kasowa is None:
            if wynik is False:
                wynik = None
            continue
        if okres.metoda_kasowa:
            return True
    return wynik


def ustaw_metode_kasowa(
    conn: sqlite3.Connection, *, profil_id: int, metoda_kasowa: bool
) -> None:
    """Wpisuje decyzję podatnika o metodzie kasowej (art. 21 ust. 1 ustawy o VAT)
    w istniejącym profilu. Jedyna droga wpisu: program nie zgaduje tej wartości.

    Metoda kasowa dotyczy wyłącznie czynnego podatnika VAT, więc profil
    zwolniony albo niezarejestrowany odmawia."""
    with transakcja(conn):
        conn.row_factory = sqlite3.Row
        wiersz = conn.execute(
            "SELECT status_vat, czestotliwosc_jpk FROM profil_podatkowy WHERE id = ?", (profil_id,)
        ).fetchone()
        if wiersz is None:
            raise NieprawidloweDaneError(
                f"Nie ma profilu podatkowego nr {profil_id}.", kod="podatki.profil"
            )
        if wiersz["status_vat"] != "czynny":
            raise NieprawidloweDaneError(
                f"Profil nr {profil_id} ma status VAT „{wiersz['status_vat']}”. Metoda "
                "kasowa dotyczy wyłącznie czynnego podatnika VAT (art. 21 ust. 1 ustawy o VAT).",
                kod="podatki.profil",
            )
        sprawdz_metode_kasowa_profilu(
            status_vat=wiersz["status_vat"],
            czestotliwosc_jpk=wiersz["czestotliwosc_jpk"],
            metoda_kasowa=metoda_kasowa,
        )
        conn.execute(
            "UPDATE profil_podatkowy SET metoda_kasowa = ? WHERE id = ?",
            (int(metoda_kasowa), profil_id),
        )


def lista(conn: sqlite3.Connection) -> tuple[ProfilPodatkowy, ...]:
    """Wszystkie profile, malejąco po dacie początku — najnowszy (zwykle
    bieżący, otwarty) pierwszy, zgodnie z kolejnością kafelków na
    makiecie `21`. W bloku `pamiec_odczytu.na_wywolanie()` czytane raz."""
    return pamiec_odczytu.raz(conn, "profile", lambda: _lista_z_bazy(conn))


def _lista_z_bazy(conn: sqlite3.Connection) -> tuple[ProfilPodatkowy, ...]:
    conn.row_factory = sqlite3.Row
    wiersze = conn.execute(
        "SELECT * FROM profil_podatkowy ORDER BY obowiazuje_od DESC"
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def obowiazujacy(conn: sqlite3.Connection, na_dzien: date) -> ProfilPodatkowy:
    """Profil obowiązujący `na_dzien` — odpowiednik `rejestr_regul
    .obowiazujaca`, tyle że dla stanu podatnika, nie dla przepisu.

    Sprawdzone: WOŁANA od przez `podatki/
    deklaracja.py::forma_na_dzien` (jedyne miejsce tamtego modułu
    rozstrzygające formę — patrz jej docstring) i wprost przez
    `uslugi/podatki.py::dane_profili_podatkowych` (ustalenie, który
    profil jest „bieżący" na ekranie kartoteki 21). Ten akapit sam
    kiedyś twierdził odwrotnie („NIE jest przez nic dziś wołana poza
    tym plikiem") — zdanie prawdziwe do, nieaktualne od integracji
    silnika, którą samo zapowiadało jako przyszłość. Nie pisz tu znowu
    „niewołana", dopóki oba czytelniki istnieją. Osobną, wciąż
    nierozstrzygniętą decyzją pozostaje TYLKO to, czy zapisana
    forma jest w ogóle skutecznie wybrana — patrz docstring modułu.

    Podnosi `podatki.brak_profilu` zamiast zwrócić `None` albo profil
    domyślny — warunku niepotwierdzonego (istnienie profilu na ten dzień)
    nie wolno policzyć jako spełniony."""
    profil = na_dzien_z_listy(lista(conn), na_dzien)
    if profil is None:
        raise PodatkiError(
            f"Żaden profil podatkowy nie obejmuje dnia {na_dzien.isoformat()}: "
            "program nie zna formy opodatkowania ani statusu VAT na ten dzień. "
            "Załóż profil w oknie „Kartoteki > Profile podatkowe”, na stronie "
            "/profile-podatkowe albo poleceniem `python -m eliczydlo podatki profil zapisz "
            "--od RRRR-MM-DD --forma-opodatkowania FORMA --status-vat STATUS "
            "--czestotliwosc-jpk CZESTOTLIWOSC --kod-urzedu-skarbowego KOD "
            "--nazwa-urzedu NAZWA --adres-urzedu ADRES`.", kod="podatki.brak_profilu"
        )
    return profil


def obowiazujacy_na_koniec_roku(conn: sqlite3.Connection, rok: int) -> ProfilPodatkowy:
    """Profil, który obowiązuje ostatniego dnia roku `rok`. Obowiązek JPK_EWP(4) ocenia
    się na koniec roku podatkowego (stan podatnika, który rok zamyka), więc profil
    zamknięty przed 31 grudnia albo zaczynający się w trakcie roku nie daje odmowy,
    o ile obowiązuje w ostatnim dniu. Brak profilu na ten dzień to `podatki.brak_profilu`."""
    return obowiazujacy(conn, date(rok, 12, 31))


def dni_okresu(okres: str, od_dzialalnosci: date) -> tuple[date, date]:
    """Dni, o które pytamy przy rozstrzyganiu stanu podatnika w miesiącu
    `okres` ('RRRR-MM'): PIERWSZY dzień okresu (przycięty do początku
    i ostatni dzień okresu. Dwa, nie trzydzieści: rejestracja
    albo zmiana profilu w trakcie miesiąca obejmuje CAŁY miesiąc (ta sama
    konwencja co `obowiazujacy_dla_okresu` wyżej), więc stan pierwszego
    i ostatniego dnia opisuje cały miesiąc. Upublicznione dla `jpk_dotyczy_okresu`
    i `jpk_kwartalny` niżej, które pytają o te same dni — dwie prywatne kopie
    tej pary rozjechałyby się przy pierwszej zmianie."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy = date(rok, miesiac, 1)
    return max(pierwszy, od_dzialalnosci), _ostatni_dzien_okresu(okres)


def poczatek_dzialalnosci(conn: sqlite3.Connection, od_dzialalnosci: date | None) -> date:
    """Dzień rozpoczęcia działalności, od którego rozstrzyga się profil przy
    składkach i zaliczkach PIT. Wołający z configiem podaje `[dzialalnosc]
    data_rozpoczecia`. Bez niego przyjmuje się dzień najstarszego profilu, bo
    profil zakłada się przy starcie działalności. Bez żadnego profilu zwraca
    `date.min`: każdy okres rozstrzyga się wtedy pierwszym dniem, więc brak
    profilu odmawia tak samo jak wcześniej."""
    if od_dzialalnosci is not None:
        return od_dzialalnosci
    najstarszy = conn.execute("SELECT MIN(obowiazuje_od) FROM profil_podatkowy").fetchone()[0]
    return date.fromisoformat(najstarszy) if najstarszy is not None else date.min


def dzien_profilu_w_okresie(okres: str, od_dzialalnosci: date) -> date:
    """Dzień, którym rozstrzyga się profil za `okres` ('RRRR-MM') przy składkach
    i zaliczkach PIT: pierwszy dzień okresu, a w miesiącu, w którym zaczęła się
    działalność, jej pierwszy dzień. Dni przed rozpoczęciem nie wymagają profilu.
    Okres cały przed działalnością zostaje przy pierwszym dniu miesiąca.

    Zmiana profilu w środku miesiąca nie dzieli go na dwie formy: miesiąc bierze
    formę z dnia rozstrzygnięcia, tak jak wcześniej bierze ją z pierwszego dnia."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy = date(rok, miesiac, 1)
    if _ostatni_dzien_okresu(okres) < od_dzialalnosci:
        return pierwszy
    return max(pierwszy, od_dzialalnosci)


def _ostatni_dzien_okresu(okres: str) -> date:
    """Ostatni dzień miesiąca `okres` ('RRRR-MM') — wspólny dla `dni_okresu`
    i wczesnej gałęzi „okres przed działalnością” w `jpk_kwartalny`, żeby
    obie liczyły go identycznie."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok_n, miesiac_n = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return date(rok_n, miesiac_n, 1) - timedelta(days=1)


#: Zdanie, które każde miejsce pokazuje, gdy VAT i JPK w okresie nie
#: dotyczą podatnika (profil zwolniony albo niezarejestrowany). Jedno źródło
#: tekstu: Płatności, kroki Wyliczenia i Wysyłki, okno, strona i przelew.
TEKST_VAT_NIE_DOTYCZY = (
    "VAT nie dotyczy: w tym okresie działalność jest zawieszona (CEIDG) albo "
    "profil podatkowy mówi „zwolniony” albo „niezarejestrowany”, więc nie ma "
    "wpłaty VAT ani deklaracji JPK."
)
#: Ta sama odmowa dla spółki: nie ma profilu podatkowego, a status VAT bierze się z kartoteki statusu VAT spółki.
TEKST_VAT_NIE_DOTYCZY_SPOLKI = (
    "VAT nie dotyczy: kartoteka statusu VAT spółki mówi „zwolniony” albo „niezarejestrowany”, więc nie ma "
    "wpłaty VAT ani deklaracji JPK."
)

#: Zdanie doklejane do komunikatów „metoda nieznana” (`None` z
#: `jpk_kwartalny`): rozróżnia brak profilu od zmiany częstotliwości
#: w miesiącu, żeby instrukcja „uzupełnij profil” nie kazała dopisywać
#: profili tam, gdzie profil jest, a dni czynne mają różne częstotliwości
#: (art. 99 ust. 3 ustawy o VAT: metoda zmienia się od pierwszego dnia
#: kwartału). Jedno źródło tekstu jak `TEKST_VAT_NIE_DOTYCZY`.
ZDANIE_O_ZMIANIE_METODY = (
    "Gdy w tym miesiącu zmieniła się częstotliwość JPK, program celowo nie "
    "wybiera metody: dni czynne mają wtedy różne częstotliwości, a metoda "
    "zmienia się od pierwszego dnia kwartału (art. 99 ust. 3 ustawy o VAT) — "
    "popraw wtedy datę obowiązowania wpisu w kartotece VAT podmiotu."
)
#: Zdanie o stanie VAT, którego program NIE rozstrzygnął (`None` z
#: `czynny_w_okresie` niżej): okres częściowo objęty profilami, bez dnia
#: czynnego. Jedno źródło tekstu jak `TEKST_VAT_NIE_DOTYCZY` wyżej.
TEKST_VAT_NIEUSTALONY = (
    "Stan VAT w tym okresie program rozstrzygnął na „nie wiem”: część dni "
    "okresu nie ma profilu podatkowego, a przy dniach z profilem program "
    "nie czyta statusu z config.toml. Uzupełnij profil w kartotece "
    "(ekran „Profile podatkowe”), obejmujący cały okres."
)

#: Baner statusu VAT „nieustalony” firmy na dziś. Okno i strona biorą go stąd, więc mówią to samo.
#: Rada wskazuje tylko pozycje, które Skrzynka pracy faktycznie pokazuje: zadania „Do decyzji” ze źródłem VAT
#: (zbycie składnika fakturą z kilkoma pozycjami, brak pokrycia w profilach). Bez takich pozycji nie ma czego wskazać.
TEKST_STATUS_NIEUSTALONY_FIRMY = (
    "Status VAT firmy na dziś jest nieustalony: program nie wie, czy firma jest czynnym podatnikiem VAT. "
    "Jeśli brakuje profilu podatkowego, uzupełnij go. Jeśli Skrzynka pracy pokazuje pozycję „Do decyzji” "
    "ze źródłem VAT z tytułem „Zbycie składnika fakturą z kilkoma pozycjami” albo „Nie wiadomo, od kiedy "
    "firma jest czynnym podatnikiem VAT”, tam widać, czego brakuje do rozstrzygnięcia."
)
#: Ten sam baner dla spółki. Jej status bierze się z kartoteki statusu VAT, nie z profilu, więc rada wskazuje kartotekę.
TEKST_STATUS_NIEUSTALONY_SPOLKI = (
    "Status VAT spółki jest nieustalony: program nie umie go rozstrzygnąć. Jeśli żaden wpis kartoteki nie obejmuje "
    "dziś, uzupełnij „Kartotekę statusu VAT spółki” niżej na tym ekranie. Jeśli wpis obejmuje dziś, nierozstrzygnięty "
    "jest limit zwolnienia z VAT: sprawdź w Skrzynce pracy pozycje „Do decyzji” ze źródłem VAT."
)




def czy_zawieszona(conn: sqlite3.Connection, dzien: date) -> bool:
    """Czy `dzien` przypada w zawieszeniu działalności wpisanym do CEIDG
    (tabela `okres_zawieszenia`, migracja 0185). Puste `do` znaczy zawieszenie
    bezterminowe. Zawieszenie nie rusza profilu podatkowego: forma i status VAT
    opisują podatnika dalej, a ta funkcja mówi tylko, czy za dzień coś się należy."""
    wiersz = conn.execute(
        "SELECT 1 FROM okres_zawieszenia WHERE od <= ? "
        "AND COALESCE(do, '9999-12-31') >= ? LIMIT 1",
        (dzien.isoformat(), dzien.isoformat()),
    ).fetchone()
    return wiersz is not None


def odpis_zawieszony(conn: sqlite3.Connection, pierwszy_dzien_miesiaca: date) -> bool:
    """Czy za miesiąc zaczynający się `pierwszy_dzien_miesiaca` odpis amortyzacyjny
    jest zakazany. Art. 22c pkt 5 ustawy o PIT: składniki nieużywane na skutek
    zawieszenia nie podlegają amortyzacji od miesiąca NASTĘPUJĄCEGO po miesiącu,
    w którym zawieszono działalność. Zakaz dotyczy więc miesiąca, w którym
    zawieszenie już trwało od jego pierwszego dnia, czyli `od` wcześniejsze niż
    pierwszy dzień miesiąca."""
    wiersz = conn.execute(
        "SELECT 1 FROM okres_zawieszenia WHERE od < ? "
        "AND COALESCE(do, '9999-12-31') >= ? LIMIT 1",
        (pierwszy_dzien_miesiaca.isoformat(), pierwszy_dzien_miesiaca.isoformat()),
    ).fetchone()
    return wiersz is not None


def zawieszony_caly_okres(conn: sqlite3.Connection, pierwszy: date, ostatni: date) -> bool:
    """Czy zawieszenie pokrywa każdy dzień od `pierwszy` do `ostatni` włącznie.
    Częściowe pokrycie daje `False`: miesiąc, w którym zawieszenie zaczęło się
    w połowie, nadal ma dni działalności, a art. 99 ust. 7a ustawy o VAT zwalnia
    z deklaracji tylko okresy objęte zawieszeniem w całości (art. 99 ust. 7b pkt 4).
    Pusty przedział (`pierwszy > ostatni`) nie jest zawieszony."""
    if pierwszy > ostatni:
        return False
    wiersze = [
        (poczatek, koniec)
        for poczatek, koniec in _okresy_zawieszenia(conn)
        if poczatek <= ostatni and koniec >= pierwszy
    ]
    biezacy = pierwszy
    for poczatek, koniec in wiersze:
        if poczatek > biezacy:
            return False
        if koniec >= ostatni:
            return True
        biezacy = max(biezacy, koniec + timedelta(days=1))
    return False


def _okresy_zawieszenia(conn: sqlite3.Connection) -> tuple[tuple[date, date], ...]:
    """Wszystkie okresy zawieszenia (od, do włącznie), od najwcześniejszego. W bloku `pamiec_odczytu.na_wywolanie()`
    czytane raz; przecięcie z przedziałem liczy `zawieszony_caly_okres` w pamięci."""
    return pamiec_odczytu.raz(conn, "okresy_zawieszenia", lambda: _okresy_zawieszenia_z_bazy(conn))


def _okresy_zawieszenia_z_bazy(conn: sqlite3.Connection) -> tuple[tuple[date, date], ...]:
    wiersze = conn.execute(
        "SELECT od, COALESCE(do, '9999-12-31') FROM okres_zawieszenia ORDER BY od, rowid"
    ).fetchall()
    return tuple((date.fromisoformat(od), date.fromisoformat(koniec)) for od, koniec in wiersze)


def _zawieszony_caly_okres_jpk(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> bool:
    """Czy zawieszenie obejmuje cały okres JPK za `okres` (art. 99 ust. 7a
    ustawy o VAT). Przy metodzie kwartalnej okresem jest kwartał, nie miesiąc:
    deklaracja kwartalna za kwartał, który tylko w części był zawieszony, nadal
    się należy. Metodę bierze z `jpk_kwartalny` tego samego miesiąca."""
    pierwszy, ostatni = dni_okresu(okres, od_dzialalnosci)
    if jpk_kwartalny(conn, okres, od_dzialalnosci) is True:
        rok, miesiac = int(okres[:4]), int(okres[5:7])
        pierwszy_miesiac_kwartalu = (miesiac - 1) // 3 * 3 + 1
        pierwszy = max(
            date(rok, pierwszy_miesiac_kwartalu, 1), od_dzialalnosci
        )
        ostatni = _ostatni_dzien_okresu(
            f"{rok:04d}-{pierwszy_miesiac_kwartalu + 2:02d}"
        )
    return zawieszony_caly_okres(conn, pierwszy, ostatni)


def _miesiace_okresu_jpk(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> tuple[str, str]:
    """Pierwszy i ostatni miesiąc ('RRRR-MM') okresu rozliczeniowego JPK za `okres`:
    sam miesiąc, a przy metodzie kwartalnej cały kwartał (art. 99 ust. 2 i 3 ustawy o VAT)."""
    if jpk_kwartalny(conn, okres, od_dzialalnosci) is True:
        rok, miesiac = int(okres[:4]), int(okres[5:7])
        pierwszy = (miesiac - 1) // 3 * 3 + 1
        return f"{rok:04d}-{pierwszy:02d}", f"{rok:04d}-{pierwszy + 2:02d}"
    return okres, okres


def _dni_kwartalu_jpk(okres: str, od_dzialalnosci: date) -> tuple[date, date]:
    """Pierwszy i ostatni dzień kwartału, w którym leży `okres`, przycięte do początku
    działalności. Metoda kwartalna i zawieszenie liczą się z całego kwartału (art. 99 ust. 2,
    3 i 7a ustawy o VAT), nie z jednego miesiąca."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    pierwszy_miesiac = (miesiac - 1) // 3 * 3 + 1
    pierwszy = max(date(rok, pierwszy_miesiac, 1), od_dzialalnosci)
    return pierwszy, _ostatni_dzien_okresu(f"{rok:04d}-{pierwszy_miesiac + 2:02d}")


def _metody_czynnych_dni(conn: sqlite3.Connection, dni: Iterable[date]) -> set[str] | None:
    """Częstotliwości JPK dni czynnych z `dni`, z kartoteki VAT. `None`, gdy któregoś dnia nie ma
    kartoteki albo dzień czynny nie ma częstotliwości: program nie zgaduje metody za dzień bez odpowiedzi."""
    metody: set[str] = set()
    for dzien in dni:
        okres = kartoteka_vat.na_dzien(conn, dzien)
        if okres is None:
            return None
        # Dzień z profilem nieczynnym nie ma metody: czy JPK w ogóle dotyczy, mówi `jpk_dotyczy_okresu`.
        if okres.status_vat == "czynny":
            if okres.czestotliwosc_jpk is None:
                return None
            metody.add(okres.czestotliwosc_jpk)
    return metody


def _deklaracja_kwartalna_bez_dnia_czynnego(
    cfg: Konfiguracja, conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> bool:
    """Czy `okres` to 3. miesiąc kwartału, w którym podatnik kwartalny był czynny, choć nie w tym
    miesiącu (np. wyrejestrowany od 1. dnia tego miesiąca). Deklaracja kwartalna składa się w 3.
    miesiącu kwartału (art. 99 ust. 2 i 3 ustawy o VAT), więc JPK za ten miesiąc się należy."""
    if int(okres[5:7]) % 3 != 0 or jpk_kwartalny(conn, okres, od_dzialalnosci) is not True:
        return False
    pierwszy, ostatni = _dni_kwartalu_jpk(okres, od_dzialalnosci)
    return czynny_w_okresie(
        cfg,
        conn,
        pierwszy_dzien=pierwszy,
        ostatni_dzien=ostatni,
        od_dzialalnosci=od_dzialalnosci,
    ) is True


def _zdarzenie_vat_w_zawieszeniu(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> tuple[bool | None, str]:
    """Czy w okresie rozliczeniowym `okres` jest zdarzenie, które znosi zwolnienie
    z art. 99 ust. 7a ustawy o VAT (art. 99 ust. 7b): WNT z rejestru nabyć towarów UE
    (pkt 2), import usług z rejestru VAT albo dostawę towarów z art. 17 ust. 1 pkt 5, w której
    nabywca jest podatnikiem (pkt 3).

    Pkt 5 obejmuje okres, w którym podatnik ma do rozliczenia czynność opodatkowaną albo korektę
    naliczonego. Takie wiersze są w rejestrze sprzedaży, raporcie kasowym, wpłatach przy metodzie
    kasowej, imporcie towarów (art. 33a, czynność z art. 5 ust. 1 pkt 3), przemieszczeniach WDT i WNT,
    dokumentach wewnętrznych ujętych w JPK, uldze na złe długi i zmianie przeznaczenia. Sprzedaż
    w zawieszeniu wystawia się tylko jako korekta FK (`faktury.wystaw._sprawdz_sprzedaz_poza_zawieszeniem`),
    więc korekta FK w pełnym miesiącu zawieszenia też znosi zwolnienie. Zwykłe zakupy tu nie liczą się,
    bo ust. 7b nie wymienia odliczenia naliczonego. Korekta zakupu na minus zmniejsza odliczenie w okresie korekty, więc
    się liczy (wiersz zwykłego zakupu z ujemnym VAT w K_41 albo K_43); na metodzie kasowej rozstrzyga ją ujemna kwota
    z `vat_kasowy.zakupy_okresu`. Korekty z `rejestr_vat_srodek_korekty` nie są ujęte,
    bo ich okres wynika z daty oddania, a nie z kolumny okresu. Korekty art. 89a i 89b (zwrot ulgi, K_46 i K_47)
    nie mają wiersza okresu, więc pyta się o nie dynamicznie razem z K_44 i K_45 (`korekty_vat.czy_korekty_w_okresie`). Pkt 1 (zwrot) jest uchylony."""
    pierwszy, ostatni = _miesiace_okresu_jpk(conn, okres, od_dzialalnosci)
    zapytania = (
        "SELECT 1 FROM rejestr_vat_import_uslug WHERE okres BETWEEN ? AND ? AND anulowany_powod IS NULL",
        "SELECT 1 FROM rejestr_vat_dostawa_art17 WHERE okres BETWEEN ? AND ? AND anulowany_powod IS NULL",
        "SELECT 1 FROM rejestr_vat_nabycie_towarow WHERE okres BETWEEN ? AND ? AND wycofane_dnia IS NULL",
        "SELECT 1 FROM rejestr_vat_przemieszczenie WHERE rodzaj IN ('wdt', 'wnt') AND anulowany_powod IS NULL AND okres BETWEEN ? AND ?",
        "SELECT 1 FROM rejestr_vat_wewnetrzny WHERE okres BETWEEN ? AND ? "
        "AND powod_braku_vat IS NULL AND anulowany_powod IS NULL",
        "SELECT 1 FROM rejestr_vat_sprzedaz WHERE okres BETWEEN ? AND ?",
        "SELECT 1 FROM rejestr_vat_zakup WHERE okres BETWEEN ? AND ? AND anulowany_powod IS NULL AND kasowa = 0 "
        "AND (k_41 LIKE '-%' OR k_43 LIKE '-%')",
        "SELECT 1 FROM rejestr_vat_raport_kasy WHERE okres BETWEEN ? AND ?",
        "SELECT 1 FROM rejestr_vat_zle_dlugi WHERE okres BETWEEN ? AND ?",
        "SELECT 1 FROM rejestr_vat_zmiana_przeznaczenia WHERE substr(data_zmiany, 1, 7) BETWEEN ? AND ?",
    )
    wiersz = conn.execute(
        " UNION ALL ".join(zapytania) + " LIMIT 1",
        (pierwszy, ostatni) * len(zapytania),
    ).fetchone()
    if wiersz is not None:
        return True, ""
    # Zapłata przy metodzie kasowej nie ma wiersza w tych tabelach: podatek należny z zapłaty (albo z 180.
    # dnia) powstaje dopiero w `vat_kasowy.wiersze_okresu`, więc pytamy o niego miesiąc po miesiącu.
    # Import w funkcji, bo `vat_kasowy` i `korekty_vat` sami importują ten moduł i na poziomie modułu powstałby cykl.
    from eliczydlo.podatki import vat_kasowy
    from eliczydlo.uslugi import korekty_vat

    rok = int(pierwszy[:4])
    nieustalone = ""
    for miesiac in range(int(pierwszy[5:7]), int(ostatni[5:7]) + 1):
        okres_miesiaca = f"{rok:04d}-{miesiac:02d}"
        if vat_kasowy.wiersze_okresu(conn, okres_miesiaca):
            return True, ""
        try:
            if korekty_vat.czy_korekty_w_okresie(conn, okres_miesiaca):
                return True, ""
            # Zakup kasowy rozstrzyga tylko ujemna kwota w jego okresie: korekta na minus zmniejsza odliczenie.
            zakupy = vat_kasowy.zakupy_okresu(conn, okres_miesiaca)
            if any(kwota < 0 for _wiersz, kwoty in zakupy for kwota in kwoty.values()):
                return True, ""
        except NieprawidloweDaneError as blad:
            # Odmowa z danych korekt (np. nieczytelny XML faktury) nie może zgubić JPK ani przewrócić listy: okres zostaje
            # nierozstrzygnięty (`None`), a generator JPK odmawia z tym powodem.
            nieustalone = nieustalone or str(blad)
    if nieustalone:
        return None, nieustalone
    return False, ""


def jpk_dotyczy_okresu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    od_dzialalnosci: date,
) -> bool | None:
    """Czy za `okres` obowiązuje JPK VAT (V7M albo V7K) — to samo pytanie co
    `czynny_w_okresie` niżej, w granicach miesiąca z `dni_okresu` (pierwszy
    dzień przycięty do `od_dzialalnosci`, ostatni dzień miesiąca). Jeden
    predykat pod obiema nazwami: ekran zaległości i ekran VAT/JPK nie mogą
    dostać dwóch różnych odpowiedzi o tym samym miesiącu.
    Okres objęty zawieszeniem w całości nie ma JPK (art. 99 ust. 7a ustawy o VAT),
    chyba że w okresie jest import usług (art. 99 ust. 7b pkt 3), wtedy JPK składany jest.
    Wołający NIE zamienia `None` na `False` (reguła twarda 5)."""
    return jpk_dotyczy_okresu_z_powodem(cfg, conn, okres, od_dzialalnosci)[0]


def jpk_dotyczy_okresu_z_powodem(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    okres: str,
    od_dzialalnosci: date,
) -> tuple[bool | None, str]:
    """Ten sam predykat co `jpk_dotyczy_okresu`, z powodem. Powód jest niepusty tylko przy `None` z zawieszenia, gdy
    odmowy z danych korekt (art. 89a i 89b, K_44, K_45 i kasowych korekt zakupu) nie da się rozstrzygnąć. Generator JPK odmawia z tym powodem; listy pokazują
    okres jako nierozstrzygnięty i nie przepadają w całości."""
    if _zawieszony_caly_okres_jpk(conn, okres, od_dzialalnosci):
        zdarzenie, powod = _zdarzenie_vat_w_zawieszeniu(conn, okres, od_dzialalnosci)
        if zdarzenie is None:
            return None, powod
        if zdarzenie is False:
            return False, ""
    pierwszy, ostatni = dni_okresu(okres, od_dzialalnosci)
    wynik = czynny_w_okresie(
        cfg,
        conn,
        pierwszy_dzien=pierwszy,
        ostatni_dzien=ostatni,
        od_dzialalnosci=od_dzialalnosci,
    )
    if wynik is False and _deklaracja_kwartalna_bez_dnia_czynnego(cfg, conn, okres, od_dzialalnosci):
        return True, ""
    return wynik, ""


def jpk_kwartalny(
    conn: sqlite3.Connection, okres: str, od_dzialalnosci: date
) -> bool | None:
    """Metoda JPK podatnika za `okres`: `True` — kwartalna (JPK_V7K, art. 99
    ust. 2 i 3 ustawy o VAT), `False` — miesięczna (JPK_V7M), `None` — metody
    nie da się rozstrzygnąć z profilu.

    Liczą się tylko dni czynne. Dzień z profilem nieczynnym nie ma metody,
    więc nie dokłada `None` i nie zmienia wyniku miesiąca, w którym podatnik
    się rejestruje albo wyrejestrowuje. `None` zwracany jest, gdy:
    - którykolwiek dzień nie ma kartoteki VAT albo jest czynny bez częstotliwości (program nie zgaduje),
    - żaden dzień miesiąca i żaden dzień kwartału nie jest czynny (wtedy wołający
      pyta najpierw `jpk_dotyczy_okresu`; miesiąc bez dnia czynnego bierze metodę z kwartału),
    - dni czynne mają różne częstotliwości (zmiana w trakcie miesiąca),
    - cały okres kończy się przed rozpoczęciem działalności (podatnik
      jeszcze nie istniał; `jpk_dotyczy_okresu` mówi wtedy `False`, więc
      wołający zwykle w ogóle tu nie dociera).
    Wołający przy `None` ODMAWIA wyboru metody z komunikatem o tym, co
    uzupełnić. Nigdy nie zamienia `None` na ciche założenie miesięczne.

    Publiczna, bo tę samą wiedzę o metodzie podatnika pokazują ekran VAT
    i JPK, płatności, terminarz i zaległości: jedno miejsce decyduje, czy
    miesiąca dotyczy JPK_V7M, czy JPK_V7K."""
    # Okres sprzed działalności: metody nie wolno wybrać, bo para dni
    # z `dni_okresu` jest odwrócona (pierwszy przycięty do
    # `od_dzialalnosci` wypada po ostatnim) i czytałaby częstotliwość
    # z profilu sprzed okresu — to samo założenie, które `None` zamyka.
    if _ostatni_dzien_okresu(okres) < od_dzialalnosci:
        return None
    metody = _metody_czynnych_dni(conn, dni_okresu(okres, od_dzialalnosci))
    if metody is not None and not metody:
        # Miesiąc bez dnia czynnego bierze metodę z kwartału: deklaracja kwartalna składa się
        # w jego 3. miesiącu (art. 99 ust. 2 i 3 ustawy o VAT).
        metody = _metody_czynnych_dni(conn, _dni_kwartalu_jpk(okres, od_dzialalnosci))
    if metody is None or len(metody) != 1:
        return None
    return metody == {"kwartalna"}


def jpk_kwartalny_na_dzien(conn: sqlite3.Connection, dzien: date) -> bool | None:
    """Metoda JPK z profilu czynnego w `dzien`: `True` — kwartalna, `False` — miesięczna, `None` — brak profilu
    albo dzień nieczynny. Po zakończeniu działalności profil kończy się jej datą, więc za miesiąc 3 kwartału metodę
    bierze się z ostatniego dnia działalności (`zaleglosci`), a nie z miesiąca, którego już nie obejmuje."""
    metody = _metody_czynnych_dni(conn, (dzien,))
    if metody is None or len(metody) != 1:
        return None
    return metody == {"kwartalna"}


def obowiazujacy_dla_okresu(
    conn: sqlite3.Connection,
    pierwszy_dzien_okresu: date,
    ostatni_dzien_okresu: date,
    data_wytworzenia: date,
) -> ProfilPodatkowy:
    """Profil właściwy dla CAŁEGO okresu rozliczeniowego (miesiąc —
    JPK_V7M; rok — JPK_PKPIR/JPK_ST), a nie dla jednego dnia — bo
    właściwość miejscowa urzędu skarbowego nie jest wyznaczana punktowo,
    tylko regułą dwupoziomową z Ordynacji podatkowej (ustawa z 29.08.1997
    r., t.j. Dz.U. z 2026 r. poz. 622 z późn. zm.; przepisy sprawdzone na żywo,
    treść ustawy — nie streszczenie):

    Art. 18 § 1: „Jeżeli w trakcie roku podatkowego lub określonego w
    odrębnych przepisach innego okresu rozliczeniowego nastąpi zdarzenie
    powodujące zmianę właściwości miejscowej organu podatkowego, organem
    podatkowym właściwym miejscowo za ten okres rozliczeniowy pozostaje
    ten organ podatkowy, który był właściwy w pierwszym dniu roku
    podatkowego lub okresu rozliczeniowego.”

    Art. 18a § 1: „Jeżeli po zakończeniu roku podatkowego lub innego
    okresu rozliczeniowego nastąpi zdarzenie powodujące zmianę
    właściwości miejscowej organu podatkowego, organem podatkowym
    właściwym miejscowo w sprawach dotyczących poprzednich lat
    podatkowych lub innych okresów rozliczeniowych jest organ właściwy po
    zaistnieniu tych zdarzeń, z zastrzeżeniem art. 18b.”

    Razem: przeprowadzka W TRAKCIE okresu nie dzieli go między dwa
    urzędy — dla całego okresu, także przy generowaniu dokumentu PO jego
    zakończeniu, liczy się urząd z PIERWSZEGO DNIA okresu (art. 18).
    Przeprowadzka PO zakończeniu okresu, a PRZED wygenerowaniem dokumentu
    za ten okres, nadpisuje to na urząd bieżący (art. 18a), ale tylko wtedy, gdy kod urzędu różni się
    od kodu z ostatniego dnia okresu — dlatego
    rozstrzygnięcie musi znać `data_wytworzenia`, nie tylko granice
    okresu. Przy dwóch zmianach (jednej w trakcie okresu, drugiej po jego
    końcu) wygrywa ta bliżej `data_wytworzenia`, bo art. 18a patrzy na
    organ właściwy PO zaistnieniu zdarzenia, nie na organ z pierwszego
    dnia okresu, gdy takie zdarzenie w ogóle zaszło po jego końcu.

    `data_wytworzenia` MUSI być TĄ SAMĄ wartością, która trafia do
    `DataWytworzeniaJPK` w nagłówku wygenerowanego pliku — wołający nie
    wolno mu liczyć jej tu drugi raz (np. kolejnym `datetime.now`),
    bo plik wygenerowany o północy dostałby wtedy dwie wzajemnie sprzeczne
    daty w jednym dokumencie, niewykrywalne inaczej niż porównaniem pól.

    ZNANE OGRANICZENIE: art. 18a stosuje się „z zastrzeżeniem art. 18b” —
    urząd, który już wszczął postępowanie lub kontrolę dotyczącą danego
    okresu, zostaje przy sprawie mimo późniejszej przeprowadzki. Ta
    funkcja o toczących się postępowaniach nic nie wie i wiedzieć nie
    może (program nie ma dostępu do rejestru spraw urzędu) — art. 18b NIE
    jest tu uwzględniony. Dotyczy to wyłącznie podatnika już objętego
    kontrolą/postępowaniem za dany okres w chwili przeprowadzki.

    Podnosi `podatki.brak_profilu`, gdy pierwszy dzień okresu albo dzień
    wytworzenia nie jest objęty żadnym profilem — ten sam wyjątek co
    `obowiazujacy`, bo znaczenie jest identyczne: program nie zna stanu
    podatnika na dzień, który musi znać."""
    urzad_bazowy = obowiazujacy(conn, pierwszy_dzien_okresu)
    profil_generacji = obowiazujacy(conn, data_wytworzenia)
    if profil_generacji.id == urzad_bazowy.id:
        return urzad_bazowy
    if profil_generacji.obowiazuje_od > ostatni_dzien_okresu:
        # Art. 18a rusza urząd tylko wtedy, gdy zdarzenie po zakończeniu okresu zmieniło właściwość: kod
        # urzędu z dnia wytworzenia musi różnić się od kodu z ostatniego dnia okresu. Gdy kod się zgadza,
        # po okresie zdarzenia nie było i urząd zostaje z pierwszego dnia okresu (art. 18).
        if profil_generacji.kod_urzedu_skarbowego != obowiazujacy(conn, ostatni_dzien_okresu).kod_urzedu_skarbowego:
            return profil_generacji
        return urzad_bazowy
    # Zmiana zaszła W TRAKCIE okresu (`profil_generacji` zaczyna się
    # najpóźniej ostatniego dnia okresu) — art. 18 każe trzymać się
    # urzędu z pierwszego dnia okresu mimo to.
    return urzad_bazowy


# ---: pierwszeństwo tego modułu nad `core.config.Konfiguracja` ---
#
# `Konfiguracja.status_vat`/`.kod_urzedu_skarbowego` (`config.toml`) i ten
# moduł (ekran 21, kartoteka „Profile podatkowe”,) opisywały do DWA
# NIEZALEŻNE miejsca dla tych samych dwóch faktów, bez ustalonego
# pierwszeństwa — kartoteka i generator JPK mogły pokazać dwie różne
# odpowiedzi na to samo pytanie, i nic nie mówiło, która kłamie.
#
# Docelowo (zadanie osobne, założone dopiero gdy ekran 21 będzie
# ZAWSZE osiągalny) `Konfiguracja.status_vat`/`.kod_urzedu_skarbowego` mają
# zniknąć — ale TERAZ nie mogą, bo wiersz tej tabeli wymaga jednocześnie
# sześciu niepustych pól (`_sprawdz_pola` wyżej: forma_opodatkowania,
# status_vat, czestotliwosc_jpk, kod_urzedu_skarbowego, nazwa_urzedu,
# adres_urzedu), z których `config.toml` zna dziś dwa — i jedno z tych
# dwóch (`kod_urzedu_skarbowego`) jest dziś puste. `forma_opodatkowania`,
# `czestotliwosc_jpk`, `nazwa_urzedu`, `adres_urzedu` nie istnieją NIGDZIE w
# programie poza kreatorem ekranu 21 — nie da się ich „zasiać” z
# `config.toml`, bo tam ich po prostu nie ma, a wymyślenie wartości byłoby
# dokładnie tym zgadywaniem, którego program gdzie indziej odmawia. Dopóki
# właściciel nie założy profilu ręcznie przez ekran 21, ta tabela może być
# pusta — to ZWYCZAJNY, osiągalny stan programu, nie awaria.
#
# Zamiast usuwania właściwości `Konfiguracja`: DWIE funkcje niżej są
# CELOWYM miejscem w programie do czytania `cfg.status_vat`/
# `cfg.kod_urzedu_skarbowego` — każdy NOWY kod, który potrzebuje jednej z
# tych dwóch wartości, ma wołać TĘ funkcję, nie właściwość `Konfiguracja`
# wprost. Profil wygrywa ZAWSZE, gdy istnieje dla żądanego dnia/okresu;
# `config.toml` jest źródłem ZAPASOWYM wyłącznie wtedy, gdy profilu
# jeszcze nie ma. `cfg` jest tu wyjątkiem od reguły „ten moduł jest
# conn-only” z docstringu na górze pliku — wyjątkiem celowym i jedynym.
#
# Czytelnicy `cfg.status_vat` w programie sięgają po config TYLKO dla dni,
# których żadna kartoteka VAT nie obejmuje: ta funkcja, `czynny_w_okresie`
# (przez nią) i `uslugi.zwolnienie_vat` (gałąź bez okresu). Szczegóły w
# docstringu `status_vat_biezacy` niżej.
def status_vat_z_configu(cfg: Konfiguracja) -> str | None:
    """Status z `config.toml`, gdy właściciel go podał; `None`, gdy pole jest puste (nowa firma, status
    jeszcze do uzupełnienia). Tam, gdzie program czyta config, `None` znaczy „nie wiem”, a nie zgadnięty status."""
    return None if cfg.status_vat_do_uzupelnienia else cfg.status_vat


def status_vat_biezacy(cfg: Konfiguracja, conn: sqlite3.Connection, na_dzien: date) -> str:
    """Status VAT na `na_dzien`, z pierwszeństwem profilu nad
    `config.toml` (— patrz komentarz sekcji wyżej).

    `config.toml` [dzialalnosc].status_vat zna tylko DWIE wartości
    (`"niezarejestrowany"|"czynny"`) — `STATUSY_VAT` (ten moduł) zna TRZY,
    `"zwolniony"` na dodatek (zwolnienie podmiotowe do limitu obrotu —
    zwyczajny, nie egzotyczny stan jednoosobowej działalności). Gałąź
    zapasowa NIE potrafi zwrócić `"zwolniony"`, bo `config.toml` nie umie
    go wyrazić — to ŚWIADOMIE nienaprawione tutaj: rozszerzanie
    `Konfiguracja` o trzecią wartość byłoby inwestowaniem w źródło, które
    ma zniknąć. Rozbieżność znika razem z właściwością, nie
    wcześniej.

    Config jest tu źródłem zapasowym: czyta go wyłącznie wtędy, gdy
    kartoteka VAT nie obejmuje `na_dzien`. Gdy status w configu jest do uzupełnienia, wynik to `nieustalony` (jak w `zwolnienie_vat.status_vat_na_dzien`). Baner ekranu VAT i JPK idzie innym
    torem: `polecenia.pobierz_status_vat_biezacy` -> `uslugi.zwolnienie_vat
    .status_vat_na_dzien`, który ma własny fallback do configu."""
    okres = kartoteka_vat.na_dzien(conn, na_dzien)
    if okres is not None:
        return okres.status_vat
    zapas = status_vat_z_configu(cfg)
    return "nieustalony" if zapas is None else zapas


def czynny_w_okresie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    pierwszy_dzien: date,
    ostatni_dzien: date,
    od_dzialalnosci: date,
) -> bool | None:
    """Czy podatnik był czynnym podatnikiem VAT w KTÓRYMKOLWIEK dniu okresu
    `pierwszy_dzien`..`ostatni_dzien` (oba włącznie) — JEDEN predykat dla
    pozycji VAT podsumowania i dla `jpk_dotyczy_okresu` wyżej, więc ten sam
    obowiązek VAT za ten sam miesiąc dostaje wszędzie tę samą odpowiedź.

    Zmiana statusu w środku okresu nie wybiera jednego dnia. Firma
    wyrejestrowana od 15 października była czynna do 14 października, więc
    październik nadal ma pozycję VAT. Firma zarejestrowana od 15 października
    nie była czynna we wrześniu, więc wrzesień jej nie ma.

    Pierwszy dzień jest przycięty do `od_dzialalnosci`: dni PRZED rozpoczęciem
    działalności (miesiąc startu firmy) nie czytają configu, bo profil od
    rozpoczęcia opisuje stan od pierwszego dnia istnienia podatnika.

    Tri-stan i fallback do `config.toml` rozchodzą się tak:
    - ŻADEN dzień okna nie ma profilu (cały okres sprzed pierwszego profilu):
      status daje `status_vat_biezacy`, czyli config — jedyne źródło opisujące
      te dni. Status w configu do uzupełnienia to `None`: brak odpowiedzi o VAT nie
      wyłącza terminów, które od VAT nie zależą.
    - Każdy dzień ma profil: liczą się wyłącznie profile.
    - Okres MIESZANY (część dni z profilem, część bez) i żaden dzień z
      profilem nie jest czynny: `None` — program nie dokłada do dni, które
      profil już opisuje, statusu z configu „na dziś”. Wołający NIE zamienia
      `None` na `False` (reguła twarda 5)."""
    # Okres sprzed działalności: podatnik jeszcze nie istniał, o jego stan
    # nie pyta się w ogóle.
    if ostatni_dzien < od_dzialalnosci:
        return False
    pierwszy = max(pierwszy_dzien, od_dzialalnosci)
    dzien_z_profilem = False
    dzien_bez_profilu = False
    dzien = pierwszy
    while dzien <= ostatni_dzien:
        okres = kartoteka_vat.na_dzien(conn, dzien)
        if okres is None:
            dzien_bez_profilu = True
        else:
            dzien_z_profilem = True
            if okres.status_vat == "czynny":
                return True
        dzien += timedelta(days=1)
    if dzien_z_profilem and dzien_bez_profilu:
        return None
    if dzien_z_profilem:
        return False
    if cfg.status_vat_do_uzupelnienia:
        return None
    return status_vat_biezacy(cfg, conn, pierwszy) == "czynny"


def kod_urzedu_dla_okresu(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    pierwszy_dzien_okresu: date,
    ostatni_dzien_okresu: date,
    data_wytworzenia: date,
) -> str:
    """Kod urzędu skarbowego właściwego dla CAŁEGO okresu (miesiąc —
    JPK_V7M i zakładka „Płatności”; rok — JPK_PKPIR/JPK_ST), z
    pierwszeństwem profilu nad `config.toml` (— patrz komentarz sekcji
    wyżej).

    Rozstrzygnięcie profilu idzie przez `obowiazujacy_dla_okresu` wyżej —
    reguła dwupoziomowa art. 18/18a Ordynacji podatkowej, patrz jej
    docstring dla źródeł i uzasadnienia. `data_wytworzenia` MUSI być tą
    samą wartością, która trafia do `DataWytworzeniaJPK` nagłówka
    generowanego pliku — wołający przekazuje ją dalej, nie liczy drugi
    raz.

    Gdy profil nie istnieje jeszcze dla żadnego z rozstrzygających dni,
    spada na `cfg.kod_urzedu_skarbowego` — który, jak PRZED, podnosi
    `KonfiguracjaError`, gdy `config.toml` [jpk].kod_urzedu_skarbowego też
    jest puste (czytelny wyjątek, nigdy cichy pusty string), a gdy kod jest
    ustawiony, lecz nie ma go w wykazie urzędów skarbowych (`podatki.urzedy`,
    z katalogu wskazanego przez `[sciezki] xsd` tej konfiguracji), odmawia
    `KonfiguracjaError` zamiast wysłać JPK do urzędu, którego program nie zna.
    Kod z KARTOTEKI (profil) spoza wykazu nadal wraca bez odmowy: profil ma
    własne ostrzeżenie o niezgodności nazwy.

    UWAGA — wcześniej ten akapit twierdził, że to jedyne miejsce
    w programie czytające `cfg.kod_urzedu_skarbowego` wprost; to zdanie
    było prawdziwe do chwili, gdy `uslugi.podatki.odbiorca_urzedu_
    skarbowego` powstało. `jpk/pkpir.py`, `jpk/st.py` i `jpk/v7m.py`
    nadal wołają WYŁĄCZNIE tę funkcję — ale `uslugi.podatki
    .odbiorca_urzedu_skarbowego` (i przez nią `dane_platnosci`,
    `uslugi.rozliczenie.platnosci_miesiaca`) czyta `cfg.kod_urzedu_
    skarbowego` DRUGI RAZ, WPROST, jako trzeci poziom WŁASNEJ precedencji
    (profil pełny z nazwą i adresem -> ten kod przez `podatki.urzedy
    .znajdz` -> odmowa) — bo potrzebuje surowego kodu do przekazania
    dalej do `urzedy.znajdz`, nie samego rozstrzygnięcia „jaki kod
    obowiązuje”, które ta funkcja już daje. Ten sam kształt zastrzeżenia
    co przy `status_vat_biezacy` wyżej — nie pisz tu znowu „jedyne
    miejsce”, dopóki oba czytelniki istnieją."""
    # Działalność może zacząć się w środku okresu (JDG od 15.03): dzień bez profilu nie rozstrzyga
    # urzędu, więc pierwszy dzień okresu przycina się do początku działalności (art. 18 Ordynacji
    # podatkowej liczy urząd z dnia rozpoczęcia). Początek to dzień najstarszego profilu, bo profil
    # zakłada się przy starcie działalności. Bez żadnego profilu `od` to date.min i nic się nie przycina.
    od = poczatek_dzialalnosci(conn, None)
    if pierwszy_dzien_okresu < od <= ostatni_dzien_okresu:
        pierwszy_dzien_okresu = od
    try:
        return obowiazujacy_dla_okresu(
            conn, pierwszy_dzien_okresu, ostatni_dzien_okresu, data_wytworzenia
        ).kod_urzedu_skarbowego
    except PodatkiError as blad:
        # Config to źródło zapasowe wyłącznie wtedy, gdy profil nie obejmuje ŻADNEGO z rozstrzygających dni.
        # Profil na jeden z nich przy braku drugiego to stan, którego program nie zna, więc odmawia.
        if blad.kod != "podatki.brak_profilu" or any(
            na_dzien_albo_brak(conn, dzien) is not None for dzien in (pierwszy_dzien_okresu, data_wytworzenia)
        ):
            raise
        kod = cfg.kod_urzedu_skarbowego
        wynik = urzedy.znajdz(kod, wykaz=urzedy.wykaz_dla(cfg))
        if not wynik.znaleziono:
            raise KonfiguracjaError(
                "config.toml [jpk] kod_urzedu_skarbowego: kod "
                f"\"{kod}\" nie występuje w wykazie urzędów skarbowych "
                f"({wynik.komunikat}). Sprawdź kod na podatki.gov.pl/"
                "urzedy-skarbowe/ albo wyszukaj urząd poleceniem "
                "python -m eliczydlo podatki urzedy --szukaj <miasto>."
            ) from None
        return kod


def na_dzien_z_listy(profile: Sequence[ProfilPodatkowy], dzien: date) -> ProfilPodatkowy | None:
    """To samo rozstrzygnięcie co `obowiazujacy`, na już odczytanej liście `lista`: najnowszy start obejmujący `dzien`.
    Lista jest malejąco po dacie początku, więc pierwszy pasujący profil jest tym, który wybrałby SQL. Brak to `None`."""
    return next(
        (p for p in profile if p.obowiazuje_od <= dzien and (p.obowiazuje_do is None or dzien <= p.obowiazuje_do)),
        None,
    )


def na_dzien_albo_brak(conn: sqlite3.Connection, na_dzien: date) -> ProfilPodatkowy | None:
    """Profil obowiązujący `na_dzien` albo `None`, gdy profilu na ten dzień nie ma.

    Brak profilu to dane podmiotu, a nie błąd programu, więc tylko ten kod jest tu odmową w wartości;
    inne błędy (na przykład uszkodzony wiersz) lecą dalej."""
    try:
        return obowiazujacy(conn, na_dzien)
    except PodatkiError as blad:
        if blad.kod != "podatki.brak_profilu":
            raise
        return None


def forma_na_1_stycznia(conn: sqlite3.Connection, rok: int, od_dzialalnosci: date) -> str | None:
    """Forma z profilu na 1 stycznia `rok`, a gdy działalność zaczęła się później, na jej dzień rozpoczęcia.
    Według niej idzie zeznanie roczne za `rok`. `None`, gdy profilu nie ma; program nie zgaduje formy."""
    profil = na_dzien_albo_brak(conn, dni_okresu(f"{rok}-01", od_dzialalnosci)[0])
    return None if profil is None else profil.forma_opodatkowania


def forma_ryczalt_dnia(conn: sqlite3.Connection, dzien: date) -> bool:
    """Czy podatnik płaci ryczałt w dniu `dzien`. Ryczałt nie prowadzi KPiR: przychód jego faktury nie idzie do KPiR,
    tylko do ewidencji przychodów ryczałtu, którą podatnik prowadzi sam. Punkt art. 12 ustawy o ryczałcie wybiera
    podatnik, więc program go nie zgaduje i wpisu za niego nie robi.

    To jedyny predykat formy dla dróg faktury (plan, zwykłe wystawienie, zaliczka, korekta, lista niezaksięgowanych),
    żeby każda z nich odróżniała ryczałt tak samo."""
    profil = na_dzien_albo_brak(conn, dzien)
    return profil is not None and profil.forma_opodatkowania == "ryczalt"
