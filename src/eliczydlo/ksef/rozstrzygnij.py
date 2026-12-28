"""Wyjście z nierozstrzygniętej próby wysyłki faktury do KSeF.

Migracja 0014 dała programowi umiejętność powiedzenia „wyszliśmy do KSeF
i nie wiemy, co się stało" — i na tym się skończyła. Faktura z otwartą
próbą była blokowana przez `faktury.wystaw` i nie dało się jej odblokować
niczym poza ręczną edycją bazy. Ten moduł domyka tę ścieżkę: pyta KSeF o
rzeczywisty stan i dopiero na tej podstawie zamyka próbę.

## Czym rozpoznajemy NASZĄ fakturę w odpowiedzi KSeF

`POST /invoices/query/metadata` z `subjectType: "Subject1"` (podmiot 1 =
sprzedawca; `ksef.pull` używa `Subject2`, bo tam chodzi o faktury, na
których jesteśmy nabywcą). Zapytanie idzie w kontekście naszej sesji, więc
zwraca faktury wystawione przez nas.

Kluczem dopasowania jest `invoiceNumber` — numer nadany przez wystawcę,
czyli pole `P_2` w FA(3), czyli DOKŁADNIE `faktura_sprzedazy.numer`
(`FV/2026/1`). Że to ten sam byt, widać w `ksef.pull._wstaw_fakture`:
tamten kod wpisuje `meta["invoiceNumber"]` do `faktura_zakupu
.numer_faktury`, obok osobnego `meta["ksefNumber"]` idącego do `nr_ksef`.
Numeru KSeF nie da się użyć jako klucza, bo właśnie jego szukamy — nadaje
go KSeF i to on jest wynikiem tej operacji, nie jej wejściem.

Dodatkową kotwicą jest `seller.nip`: gdy KSeF go zwraca, musi zgadzać się
z NIP-em firmy z `config.toml`. Ma to znaczenie zwłaszcza na środowisku
testowym, które nie jest odizolowane między integratorami.

## Trzy wyniki i asymetria między nimi

`doszla` / `nie_doszla` / `nierozstrzygniete`. Te trzy nie są równorzędne:
błędne `doszla` zostawia fakturę oznaczoną numerem, którego nie ma (widać
przy pierwszym uzgodnieniu), a błędne `nie_doszla` powoduje ponowną
wysyłkę faktury, która w KSeF już jest — czyli duplikat w rejestrze
krajowym, dokładnie to, przed czym broni migracja 0014. Dlatego KAŻDA
wątpliwość — niedostępny KSeF, odrzucone zapytanie, zbyt świeża próba —
kończy się `nierozstrzygniete`, nigdy `nie_doszla`.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import httpx

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.dokumenty import model as dokumenty_model
from eliczydlo.ksef import auth, ponawianie
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import wyslij as ksef_wyslij
from eliczydlo.bledy import KsefError, nazwa_bledu
from eliczydlo.ksef.auth import SesjaKSeF
from eliczydlo.ksef.numer import blad_numeru_ksef

_HTTP_TIMEOUT_S = 60.0
_STRONA_ROZMIAR = 100

# Okno zapytania: ±48 h wokół `rozpoczeto_ts`.
#
# `rozpoczeto_ts` stawia SQLite na TEJ maszynie (`strftime('now')`, UTC),
# a daty w metadanych stawia serwer MF. Oba są w UTC, więc różnica to
# wyłącznie rozjazd zegarów — przy działającej synchronizacji czasu
# Windows sekundy, ale maszyna z padniętą baterią CMOS albo ręcznie
# przestawioną datą potrafi rozjechać się o godziny lub całą dobę. Do
# tego dochodzi opóźnienie po stronie KSeF między przyjęciem dokumentu a
# udostępnieniem go w wyszukiwaniu.
#
# Asymetria kosztów rozstrzyga szerokość: okno za szerokie kosztuje kilka
# dodatkowych wierszy do odfiltrowania po numerze faktury, okno za wąskie
# daje fałszywe „nie doszła" — czyli duplikat w rejestrze krajowym. Doba
# w każdą stronę pokryłaby typowy rozjazd; dwie dają zapas na wypadek
# błędu o pełną dobę (najczęstsza pomyłka przy ręcznym ustawianiu daty).
# 96 h łącznie to i tak dwa rzędy wielkości poniżej limitu ~3 miesięcy na
# zakres jednego zapytania (`pull._OKNO_MAX_DNI`), więc mieści się w
# jednym żądaniu.
_OKNO_MARGINES = timedelta(hours=48)

# Karencja przed werdyktem „nie doszła": 30 minut od `rozpoczeto_ts`.
#
# „Nie znalazłem" znaczy „nie ma" dopiero wtedy, gdy KSeF miał czas
# fakturę przyjąć, ponumerować i pokazać w wyszukiwaniu. Sam polling
# statusu sesji w `ksef.wyslij` trwa do 90 sekund, a indeksowanie
# metadanych jest po stronie MF asynchroniczne. Rozstrzyganie próby jest
# operacją ratunkową uruchamianą przez człowieka po awarii, więc pół
# godziny zwłoki nikogo nie kosztuje, a chroni przed najgorszym z trzech
# możliwych wyników. Kto ma termin i nie może czekać — sprawdza fakturę w
# aplikacji KSeF i używa `rozstrzygnij_recznie`.
KARENCJA_ROZSTRZYGANIA = timedelta(minutes=30)

Rozstrzygniecie = Literal["doszla", "nie_doszla", "nierozstrzygniete", "odrzucona"]


@dataclass(frozen=True)
class WynikRozstrzygniecia:
    proba_id: int | None
    faktura_id: int
    numer: str
    wynik: Rozstrzygniecie
    nr_ksef: str | None
    powod: str
    reczne: bool
    #: Ostrzeżenia o stanie sekretu KSeF użytego przy TYM zapytaniu o
    #: rozstrzygnięcie — puste dla `reczne=True` (rozstrzygnięcie
    #: ręczne nie łączy się z KSeF w ogóle) i dla ścieżek, w których samo
    #: uwierzytelnienie zawiodło (nie ma wtedy sesji, z której wziąć
    #: ostrzeżenie — awaria auth ma już własny, inny komunikat w `powod`).
    ostrzezenia_bezpieczenstwa: tuple[str, ...] = ()
    #: Czy „nierozstrzygnięte" wzięło się z tego, że KSeF był
    #: NIEOSIĄGALNY (brak łącza, timeout), a nie z tego, że odpowiedział
    #: niejednoznacznie. Zawsze `False` poza ścieżką `nierozstrzygniete`.
    #:
    #: Istnieje dla stanu 6: oba
    #: przypadki wracają dziś tym samym `wynik="nierozstrzygniete"` i
    #: dla WARSTWY DOMENOWEJ słusznie są tym samym — „nadal nie wiem",
    #: nigdy „nie doszła". Ale dla właściciela to dwie różne sytuacje z
    #: dwoma różnymi następnymi krokami: „poczekaj, aż wróci łącze"
    #: kontra „KSeF odpowiedział, ale nie o tej fakturze — sprawdź ją
    #: ręcznie". `powod` niesie tę różnicę wyłącznie w wolnym tekście,
    #: a ekran nie ma prawa zgadywać jej przez szukanie nazw klas
    #: wyjątków w napisie.
    #:
    #: Pole ADDYTYWNE, z wartością domyślną — żaden istniejący wołający
    #: ani test nie musi o nim wiedzieć.
    usluga_nieosiagalna: bool = False

    @property
    def zamknieta(self) -> bool:
        """Czy próba przestała blokować wysyłkę tej faktury."""
        return self.wynik != "nierozstrzygniete"


def wczytaj_probe(conn: sqlite3.Connection, proba_id: int) -> sqlite3.Row:
    """Otwarta próba o tym id, razem z danymi faktury. Zamknięta albo
    nieistniejąca próba to odmowa `KsefError` (`ksef.rozstrzygnij`) — cicha zgoda byłaby tu
    najgorszym wyjściem, bo wołający prosi o zamknięcie czegoś, czego nie
    ma."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        """
        SELECT p.id, p.faktura_id, p.srodowisko, p.rozpoczeto_ts, p.zakonczono_ts,
               p.wynik, p.szczegoly, f.numer, f.status AS status_faktury,
               f.nr_ksef AS nr_ksef_faktury, f.sprzedawca_nip AS sprzedawca_nip
        FROM proba_wysylki_ksef p
        JOIN faktura_sprzedazy f ON f.id = p.faktura_id
        WHERE p.id = ?
        """,
        (proba_id,),
    ).fetchone()
    if wiersz is None:
        raise KsefError(
            f"Nie ma próby wysyłki o id={proba_id}. Otwarte próby wypisuje "
            "`python -m eliczydlo ksef proby`.", kod="ksef.rozstrzygnij")
    if wiersz["zakonczono_ts"] is not None:
        raise KsefError(
            f"Próba id={proba_id} (faktura {wiersz['numer']}) jest już "
            f"rozstrzygnięta: {wiersz['wynik']} o {wiersz['zakonczono_ts']}. "
            "Nie ma czego zamykać.", kod="ksef.rozstrzygnij")
    return wiersz


def _blad_http(odpowiedz: httpx.Response, komunikat: str) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError(
        komunikat, request=odpowiedz.request, response=odpowiedz
    )


def _zapytaj_o_nasze_faktury(
    http: httpx.Client,
    base_url: str,
    sesja: SesjaKSeF,
    okno_od: datetime,
    okno_do: datetime,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Metadane faktur, na których to MY jesteśmy sprzedawcą, w podanym
    oknie. Błąd HTTP leci wyżej jako wyjątek — wołający zamienia go na
    `nierozstrzygniete`, nigdy na `nie_doszla`."""
    faktury: list[dict[str, Any]] = []
    page = 0
    while True:
        r = ponawianie.wywolaj_z_ponowieniem(
            lambda: http.post(
                f"{base_url}/invoices/query/metadata",
                params={
                    "pageOffset": page,
                    "pageSize": _STRONA_ROZMIAR,
                    "sortOrder": "Asc",
                },
                json={
                    "subjectType": "Subject1",  # Podmiot 1 = sprzedawca, czyli my
                    "dateRange": {
                        # Data przyjęcia dokumentu przez KSeF — jedyna z dat w
                        # metadanych, która leży blisko `rozpoczeto_ts`.
                        # ŚWIADOMIE NIE `PermanentStorage` (tej używa `pull`):
                        # data trwałego zapisu bywa nadawana z opóźnieniem, więc
                        # faktura przyjęta minutę temu mogłaby w takim zapytaniu
                        # nie wystąpić wcale — a „nie znalazłem" znaczyłoby wtedy
                        # „jeszcze nie zapisano", nie „nie ma".
                        "dateType": "Invoicing",
                        "from": okno_od.isoformat(),
                        "to": okno_do.isoformat(),
                    },
                },
                headers=sesja.naglowek_autoryzacji,
            ),
            metoda="POST",
            sciezka="/invoices/query/metadata",
            wyjatek=_blad_http,
            conn=conn,
        )
        if r.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"POST /invoices/query/metadata odrzucone ({r.status_code}): {r.text}",
                request=r.request,
                response=r,
            )
        strona = r.json()
        faktury.extend(strona.get("invoices") or [])
        if not strona.get("hasMore"):
            return faktury
        page += 1


def _dopasuj(
    faktury: list[dict[str, Any]], numer: str, nasz_nip: str
) -> list[dict[str, Any]]:
    """WSZYSTKIE faktury o naszym numerze własnym, wystawione przez nas.
    Gdy KSeF nie zwraca NIP-u sprzedawcy, zostaje sam numer — zapytanie i
    tak poszło w kontekście `Subject1`, więc innych wystawców w
    odpowiedzi być nie powinno.

    Zwraca LISTĘ, celowo nie pojedynczy wynik ani `None`: więcej niż
    jedno dopasowanie nie wolno rozstrzygać wyborem „pierwszy z brzegu"
    (poprzednia wersja tej funkcji tak robiła) — ciche pominięcie drugiego
    trafienia ukrywałoby dokładnie to, przed czym broni migracja 0014:
    prawdziwy duplikat faktury w rejestrze krajowym. Wołający
    (`rozstrzygnij`) sam decyduje, co zrobić z więcej niż jednym
    trafieniem — i decyduje się na `nierozstrzygniete`, nie na zgadywanie."""
    dopasowania: list[dict[str, Any]] = []
    for meta in faktury:
        if meta.get("invoiceNumber") != numer:
            continue
        nip_sprzedawcy = (meta.get("seller") or {}).get("nip")
        if nip_sprzedawcy is not None and nip_sprzedawcy != nasz_nip:
            continue
        dopasowania.append(meta)
    return dopasowania


def _zamknij(
    conn: sqlite3.Connection,
    proba: sqlite3.Row,
    *,
    doszla: bool,
    nr_ksef: str | None,
    powod: str,
    reczne: bool,
    uzasadnienie: str | None = None,
) -> WynikRozstrzygniecia:
    """Jedna transakcja: stan faktury + zamknięcie próby + wpis do
    dziennika. Rozdzielenie tych trzech zapisów na osobne transakcje
    dawałoby stan, w którym faktura ma numer KSeF, a próba nadal blokuje
    wysyłkę (albo odwrotnie).

    Straż W transakcji, na świeżym stanie: gdy próba jest już zamknięta
    (ręcznie albo przez inne rozstrzygnięcie w czasie zapytania do KSeF)
    albo gdy faktura ma już zapisany numer KSeF (z
    wcześniejszego rozstrzygnięcia INNEJ próby tej samej faktury — normalnie
    niemożliwe, bo `odmow_gdy_otwarta` blokuje drugą wysyłkę, ale ta baza
    widziała już samodzielny SQL i ręczne stany), a to rozstrzygnięcie
    chce zapisać INNY numer — odmawia. Cichy nadpis jednego numeru KSeF
    drugim jest dokładnie tym ryzykiem, przed którym ma bronić migracja
    0014: dwie „prawdziwe" wysyłki tej samej faktury nie mogą się złożyć w
    jeden cichy zapis."""
    operacja = (
        "faktura_proba_rozstrzygnieta_recznie"
        if reczne
        else "faktura_proba_rozstrzygnieta"
    )
    dane_po: dict[str, Any] = {
        "faktura_id": proba["faktura_id"],
        "numer": proba["numer"],
        "proba_id": proba["id"],
        "srodowisko": proba["srodowisko"],
        "rozpoczeto_ts": proba["rozpoczeto_ts"],
        # Klucz, po którym w dzienniku odróżnia się ustalenie programu od
        # decyzji człowieka. Nazwa operacji niesie to samo — celowo
        # dwukrotnie, bo eksport dziennika bywa czytany oboma sposobami.
        "sposob": "reczny" if reczne else "automatyczny",
        "rozstrzygniecie": "doszla" if doszla else "nie_doszla",
        "nr_ksef": nr_ksef,
        "powod": powod,
    }
    if uzasadnienie is not None:
        dane_po["uzasadnienie"] = uzasadnienie

    with transakcja(conn):
        # Stan czytany W transakcji (BEGIN IMMEDIATE), a nie z `proba` wczytanej przed zapytaniem
        # do KSeF: w tym czasie ręczne rozstrzygnięcie mogło już zamknąć próbę albo ustalić numer
        # KSeF tej faktury (C322#4). Zamkniętej próby i cudzego numeru nie wolno nadpisać po cichu.
        swiezy = conn.execute(
            """
            SELECT p.zakonczono_ts, f.nr_ksef AS nr_ksef_faktury
              FROM proba_wysylki_ksef AS p
              JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id
             WHERE p.id = ?
            """,
            (proba["id"],),
        ).fetchone()
        if swiezy["zakonczono_ts"] is not None:
            raise KsefError(
                f"Próba id={proba['id']} wysyłki faktury {proba['numer']} została zamknięta, "
                "zanim przyszła odpowiedź KSeF. Wynik tego zapytania nic nie zapisuje; "
                "zostaje zamknięcie, które zapisał ręczny zapis albo wcześniejsze "
                "rozstrzygnięcie. Sprawdź je w dzienniku zdarzeń.",
                kod="ksef.rozstrzygnij",
            )
        nr_ksef_istniejacy = swiezy["nr_ksef_faktury"]
        if doszla and nr_ksef and nr_ksef_istniejacy and nr_ksef_istniejacy != nr_ksef:
            raise KsefError(
                f"Faktura {proba['numer']} ma już zapisany numer KSeF "
                f"({nr_ksef_istniejacy}), a rozstrzygnięcie próby "
                f"id={proba['id']} chce zapisać INNY numer ({nr_ksef}). Przy "
                "normalnej pracy się to nie zdarza — najpewniej ta faktura "
                "ma więcej niż jedną otwartą próbę wysyłki i któraś inna już "
                "ustaliła inny numer KSeF. Program ODMAWIA nadpisania: "
                "sprawdź ręcznie w aplikacji KSeF, który numer jest "
                "prawdziwy, zanim cokolwiek zapiszesz (otwarte próby: "
                "`python -m eliczydlo ksef proby`).", kod="ksef.rozstrzygnij")
        if doszla:
            conn.execute(
                """
                UPDATE faktura_sprzedazy SET
                    status = 'przyjeta', nr_ksef = ?,
                    zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE id = ?
                """,
                (nr_ksef, proba["faktura_id"]),
            )
            dokumenty_model.ustaw_nr_ksef(
                conn,
                encja_typ="faktura_sprzedazy",
                encja_id=proba["faktura_id"],
                nr_ksef=nr_ksef,
            )
        conn.execute(
            """
            UPDATE proba_wysylki_ksef SET
                zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                wynik = ?, nr_ksef = ?, szczegoly = ?
            WHERE id = ?
            """,
            (
                # 'blad' zamiast 'odrzucona': KSeF niczego nie odrzucił,
                # dokument do niego nie dotarł. CHECK z migracji 0014
                # dopuszcza obie wartości, a ta mówi prawdę.
                "przyjeta" if doszla else "blad",
                nr_ksef,
                powod if uzasadnienie is None else f"{powod} | {uzasadnienie}",
                proba["id"],
            ),
        )
        dziennik.zapisz(
            conn,
            operacja=operacja,
            encja="faktura_sprzedazy",
            dane_przed={
                "status": proba["status_faktury"],
                "proba_otwarta": True,
            },
            dane_po=dane_po,
        )

    return WynikRozstrzygniecia(
        proba_id=proba["id"],
        faktura_id=proba["faktura_id"],
        numer=proba["numer"],
        wynik="doszla" if doszla else "nie_doszla",
        nr_ksef=nr_ksef,
        powod=powod,
        reczne=reczne,
    )


def _skrot_xml_faktury(conn: sqlite3.Connection, faktura_id: int) -> str | None:
    """Skrót SHA-256 bajtów naszego XML w kodowaniu z wysyłki (`ksef.wyslij`: base64 standardowe), albo
    `None`, gdy pliku nie ma. Bez pliku nie da się porównać skrótu, więc wynik zostaje nierozstrzygnięty."""
    wiersz = conn.execute(
        "SELECT sciezka_xml FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None or not wiersz[0]:
        return None
    sciezka = Path(wiersz[0])
    if not sciezka.is_file():
        return None
    return base64.b64encode(hashlib.sha256(sciezka.read_bytes()).digest()).decode("ascii")


def _nierozstrzygniete(
    proba: sqlite3.Row, powod: str, *, usluga_nieosiagalna: bool = False
) -> WynikRozstrzygniecia:
    """Wynik, który NICZEGO nie zapisuje. Próba zostaje otwarta, faktura
    zablokowana, a wołający dostaje wprost informację, że stan nadal nie
    jest znany.

    `usluga_nieosiagalna` NIE zmienia rozstrzygnięcia — zmienia wyłącznie
    to, co ekran może o nim powiedzieć (patrz pole w
    `WynikRozstrzygniecia`)."""
    return WynikRozstrzygniecia(
        proba_id=proba["id"],
        faktura_id=proba["faktura_id"],
        numer=proba["numer"],
        wynik="nierozstrzygniete",
        nr_ksef=None,
        powod=powod,
        reczne=False,
        usluga_nieosiagalna=usluga_nieosiagalna,
    )


def rozstrzygnij(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    http: httpx.Client | None = None,
    teraz: datetime | None = None,
) -> WynikRozstrzygniecia:
    """Pyta KSeF, czy faktura z otwartej próby `proba_id` u niego jest.

    Środowisko bierze się z WIERSZA PRÓBY, nie z konfiguracji ani z
    parametru — pytamy dokładnie ten system, do którego wtedy wyszliśmy.

    Rozmowa z KSeF leży poza jakąkolwiek transakcją; zapisuje dopiero
    krótka transakcja z wynikiem (`_zamknij`). Przy wyniku
    `nierozstrzygniete` nie zapisuje się nic."""
    proba = wczytaj_probe(conn, proba_id)
    srodowisko: str = proba["srodowisko"]
    base_url = cfg.ksef_base_url(srodowisko)

    rozpoczeto = datetime.fromisoformat(
        proba["rozpoczeto_ts"].replace("Z", "+00:00")
    )
    if rozpoczeto.tzinfo is None:
        rozpoczeto = rozpoczeto.replace(tzinfo=timezone.utc)
    teraz = teraz or datetime.now(timezone.utc)

    wlasny_klient = http is None
    klient = http or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        sesja = auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=klient, conn=conn)
        faktury = _zapytaj_o_nasze_faktury(
            klient,
            base_url,
            sesja,
            rozpoczeto - _OKNO_MARGINES,
            rozpoczeto + _OKNO_MARGINES,
            conn,
        )
    except Exception as blad:
        # Każda awaria rozmowy z KSeF — brak sieci, odmowa uwierzytelnienia,
        # odrzucone zapytanie — znaczy „nadal nie wiem", nigdy „nie doszła".
        # Rozstrzygnięcie zostaje więc IDENTYCZNE dla wszystkich; różnicuje
        # się wyłącznie to, czy dało się w ogóle dobić do usługi
        # (`httpx.TransportError` = połączenie się nie odbyło, w odróżnieniu
        # od `HTTPStatusError`, gdzie KSeF ODPOWIEDZIAŁ, choćby odmownie).
        return _nierozstrzygniete(
            proba,
            f"KSeF ({srodowisko}) nie odpowiedział rozstrzygająco: "
            f"{nazwa_bledu(blad)}: {blad}",
            usluga_nieosiagalna=isinstance(blad, httpx.TransportError),
        )
    finally:
        if wlasny_klient:
            klient.close()

    # Ostrzeżenie o sekrecie zebrane RAZ, z sesji tego wywołania — każdy
    # `return` niżej (poza ścieżkami wyżej, gdzie samo uwierzytelnienie
    # zawiodło i `sesja` nie istnieje) niesie je dalej przez `replace`,
    # zamiast dublować parametr `ostrzezenia_bezpieczenstwa` w `_zamknij`/
    # `_nierozstrzygniete` (— ten sam wybór co `SesjaKSeF` niżej w
    # łańcuchu: jedno miejsce, nie parametr przez pół warstwy).
    ostrzezenia_bezpieczenstwa = tuple(sesja.ostrzezenia_bezpieczenstwa)

    dopasowania = _dopasuj(faktury, proba["numer"], cfg.firma_nip)
    if len(dopasowania) > 1:
        numery_ksef = ", ".join(str(m.get("ksefNumber")) for m in dopasowania)
        return replace(
            _nierozstrzygniete(
                proba,
                f"KSeF zwrócił {len(dopasowania)} faktur pasujących do numeru "
                f"{proba['numer']} (numery KSeF: {numery_ksef}) — wygląda to na "
                "duplikat w rejestrze krajowym. Program nie zgaduje, którą z "
                "nich uznać za właściwą; wymaga ręcznego sprawdzenia w "
                "aplikacji KSeF.",
            ),
            ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
        )
    trafienie = dopasowania[0] if dopasowania else None
    if trafienie is not None:
        nr_ksef = trafienie.get("ksefNumber")
        if not nr_ksef:
            return replace(
                _nierozstrzygniete(
                    proba,
                    f"KSeF zna fakturę {proba['numer']}, ale nie podał jej numeru "
                    "KSeF w metadanych — stan pozostaje nieznany.",
                ),
                ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
            )
        # Numer KSeF to nie dowód: KSeF może mieć w tym samym numerze fakturę cudzą. Uznajemy ją za naszą
        # tylko, gdy skrót dokumentu z metadanych zgadza się ze skrótem naszego XML. Pole `invoiceHash`
        # (SHA-256 w base64) opisuje schemat `InvoiceMetadata` w API KSeF. Brak pola albo inny skrót dają wynik
        # nierozstrzygnięty z numerem do ręcznego sprawdzenia, nigdy „doszła”.
        skrot_ksef = trafienie.get("invoiceHash")
        skrot_lokalny = _skrot_xml_faktury(conn, proba["faktura_id"])
        if not skrot_ksef:
            return replace(
                _nierozstrzygniete(
                    proba,
                    f"KSeF zna fakturę {proba['numer']} (numer KSeF {nr_ksef}), ale w metadanych nie ma skrótu "
                    "dokumentu (pole invoiceHash), więc nie da się sprawdzić, że to nasza faktura, a nie cudza o tym "
                    "samym numerze. Stan pozostaje nieznany: sprawdź ten numer KSeF w aplikacji KSeF.",
                ),
                ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
            )
        if skrot_lokalny is None:
            return replace(
                _nierozstrzygniete(
                    proba,
                    f"Nie ma pliku XML faktury {proba['numer']}, więc nie da się porównać skrótu z KSeF "
                    f"(numer KSeF {nr_ksef}). Stan pozostaje nieznany: sprawdź fakturę ręcznie.",
                ),
                ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
            )
        if skrot_ksef != skrot_lokalny:
            return replace(
                _nierozstrzygniete(
                    proba,
                    f"Skrót dokumentu w KSeF pod numerem {nr_ksef} nie zgadza się ze skrótem naszego XML faktury "
                    f"{proba['numer']}. To może być cudza faktura o tym samym numerze: program jej nie uznaje za naszą. "
                    "Sprawdź ten numer ręcznie w aplikacji KSeF.",
                ),
                ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
            )
        return replace(
            _zamknij(
                conn,
                proba,
                doszla=True,
                nr_ksef=str(nr_ksef),
                powod=(
                    f"KSeF ({srodowisko}) potwierdził fakturę {proba['numer']} "
                    f"o numerze {nr_ksef}. UPO nie zostało przy tym pobrane — "
                    "rozstrzygnięcie ustala numer KSeF, nie dokument UPO."
                ),
                reczne=False,
            ),
            ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
        )

    if ksef_proba.dostala_duplikat(proba):
        # KSeF odpowiedział na tę próbę duplikatem (440): numer jest zajęty przez inny dokument, więc brak faktury
        # w metadanych nie dowodzi, że wysyłka nie doszła. Próba zostaje otwarta do decyzji człowieka.
        return replace(
            _nierozstrzygniete(
                proba,
                f"KSeF odpowiedział na próbę wysyłki faktury {proba['numer']} duplikatem (kod 440): numer jest "
                "zajęty przez inny dokument, więc próby nie wolno uznać za niedoszłą. Rozstrzygnij ją "
                "`ksef rozstrzygnij-recznie` albo zamknij numer `ksef odrzuc-numer-zajety`. Próba zostaje otwarta.",
            ),
            ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
        )
    if teraz - rozpoczeto < KARENCJA_ROZSTRZYGANIA:
        minuty = int(KARENCJA_ROZSTRZYGANIA.total_seconds() // 60)
        return replace(
            _nierozstrzygniete(
                proba,
                f"KSeF ({srodowisko}) nie zna jeszcze faktury {proba['numer']}, ale "
                f"od próby wysyłki ({proba['rozpoczeto_ts']}) nie minęło {minuty} "
                "minut. Za wcześnie, żeby uznać, że faktura nie doszła — KSeF "
                "udostępnia metadane z opóźnieniem. Spróbuj ponownie za chwilę.",
            ),
            ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
        )

    return replace(
        _zamknij(
            conn,
            proba,
            doszla=False,
            nr_ksef=None,
            powod=(
                f"KSeF ({srodowisko}) nie zna faktury {proba['numer']} w oknie "
                f"±{int(_OKNO_MARGINES.total_seconds() // 3600)} h wokół próby "
                f"({proba['rozpoczeto_ts']}) — wysyłka nie doszła."
            ),
            reczne=False,
        ),
        ostrzezenia_bezpieczenstwa=ostrzezenia_bezpieczenstwa,
    )


def odrzuc_numer_zajety(
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    uzasadnienie: str,
    potwierdzono: bool = False,
) -> WynikRozstrzygniecia:
    """Zamyka próbę, którą KSeF odrzucił kodem 440, bo pod numerem tej faktury jest już INNY dokument.

    Faktura dostaje status 'odrzucona' z powodem, tak jak przy odrzuceniu przez KSeF, więc fakturę
    zastępczą wystawia się istniejącą drogą (`faktury wystaw --zastepuje`). Próba zamyka się wynikiem
    'odrzucona' i przestaje blokować dosyłkę następnych faktur.

    Program nie zgaduje, czy 440 dotyczy tej faktury — to decyzja człowieka, którą trzeba potwierdzić
    i uzasadnić. Odmowa, gdy brak potwierdzenia albo uzasadnienia, gdy próba nie dostała 440 (pozostałe
    stany rozstrzygają `rozstrzygnij` i `rozstrzygnij_recznie`), gdy faktura ma już numer KSeF albo gdy
    próba jest już zamknięta."""
    if not potwierdzono:
        raise KsefError(
            "Odrzucenie numeru zajętego zmienia stan faktury na podstawie tego, co sprawdziłeś w KSeF, "
            "więc wymaga jawnego potwierdzenia (`--potwierdzam`).", kod="ksef.rozstrzygnij")
    if not uzasadnienie.strip():
        raise KsefError(
            "Odrzucenie numeru zajętego wymaga uzasadnienia — co dokładnie sprawdziłeś i gdzie "
            "(`--uzasadnienie \"...\"`).", kod="ksef.rozstrzygnij")

    proba = wczytaj_probe(conn, proba_id)
    numer = proba["numer"]
    if not ksef_proba.dostala_duplikat(proba):
        raise KsefError(
            f"Próba id={proba_id} (faktura {numer}) nie dostała odpowiedzi 440 (duplikat w KSeF). "
            "Ta droga jest tylko dla numeru zajętego przez inny dokument. Pozostałe próby rozstrzyga "
            "`ksef rozstrzygnij` albo `ksef rozstrzygnij-recznie`.", kod="ksef.rozstrzygnij")

    powod = (
        f"KSeF odrzucił wysyłkę faktury {numer} kodem 440: pod tym numerem jest w KSeF inny dokument. "
        "Człowiek sprawdził to w aplikacji KSeF i potwierdził, że to nie jest ta faktura. "
        "Faktura nie została przyjęta; fakturę zastępczą wystawia się z nowym numerem."
    )
    with transakcja(conn):
        # Stan czytany W transakcji: między wczytaniem próby a zapisem ktoś mógł ją już zamknąć
        # albo nadać fakturze numer KSeF. Wtedy odmowa, bo zamknięcia nie wolno nadpisać po cichu.
        swiezy = conn.execute(
            """
            SELECT p.zakonczono_ts, p.szczegoly, f.status, f.nr_ksef
              FROM proba_wysylki_ksef AS p
              JOIN faktura_sprzedazy AS f ON f.id = p.faktura_id
             WHERE p.id = ?
            """,
            (proba_id,),
        ).fetchone()
        if swiezy["zakonczono_ts"] is not None:
            raise KsefError(
                f"Próba id={proba_id} (faktura {numer}) została zamknięta, zanim doszło odrzucenie. "
                "Nic nie zapisano; sprawdź ją w `ksef proby` i dzienniku zdarzeń.", kod="ksef.rozstrzygnij")
        if swiezy["nr_ksef"] is not None:
            raise KsefError(
                f"Faktura {numer} ma już numer KSeF ({swiezy['nr_ksef']}), więc nie może zostać odrzucona. "
                "Nic nie zapisano.", kod="ksef.rozstrzygnij")
        if swiezy["status"] not in ("robocza", "offline"):
            raise KsefError(
                f"Faktura {numer} ma status {swiezy['status']!r}, a odrzucić numer zajęty można tylko "
                "fakturę robocza albo offline. Nic nie zapisano.", kod="ksef.rozstrzygnij")
        cur = conn.execute(
            """
            UPDATE faktura_sprzedazy SET
                status = 'odrzucona', powod_odrzucenia = ?,
                zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ? AND status IN ('robocza', 'offline') AND nr_ksef IS NULL
            """,
            (powod, proba["faktura_id"]),
        )
        if not cur.rowcount:
            raise KsefError(
                f"Faktura {numer} nie jest już w stanie, w którym można ją odrzucić. Nic nie zapisano.",
                kod="ksef.rozstrzygnij")
        cur = conn.execute(
            """
            UPDATE proba_wysylki_ksef SET
                zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                wynik = 'odrzucona', szczegoly = ?
            WHERE id = ? AND zakonczono_ts IS NULL
            """,
            (f"{swiezy['szczegoly']} | {powod} | uzasadnienie: {uzasadnienie.strip()}", proba_id),
        )
        if not cur.rowcount:
            raise KsefError(
                f"Próba id={proba_id} (faktura {numer}) nie jest już otwarta. Nic nie zapisano.",
                kod="ksef.rozstrzygnij")
        dziennik.zapisz(
            conn,
            operacja="faktura_numer_zajety_recznie",
            encja="faktura_sprzedazy",
            dane_przed={"status": proba["status_faktury"], "proba_otwarta": True},
            dane_po={
                "faktura_id": proba["faktura_id"],
                "numer": numer,
                "proba_id": proba_id,
                "srodowisko": proba["srodowisko"],
                "sposob": "reczny",
                "rozstrzygniecie": "odrzucona",
                "powod": powod,
                "uzasadnienie": uzasadnienie.strip(),
            },
        )
    return WynikRozstrzygniecia(
        proba_id=proba_id,
        faktura_id=proba["faktura_id"],
        numer=numer,
        wynik="odrzucona",
        nr_ksef=None,
        powod=powod,
        reczne=True,
    )


def _proby_szkicu(conn: sqlite3.Connection, faktura_id: int) -> list[sqlite3.Row]:
    """Wszystkie próby faktury w kolejności powstawania, z danymi faktury. Pusta lista, gdy próby nie było."""
    conn.row_factory = sqlite3.Row
    return conn.execute(
        """
        SELECT p.id, p.faktura_id, p.srodowisko, p.rozpoczeto_ts, p.zakonczono_ts, p.wynik, p.szczegoly,
               f.numer, f.status AS status_faktury, f.sprzedawca_nip AS sprzedawca_nip
        FROM proba_wysylki_ksef p
        JOIN faktura_sprzedazy f ON f.id = p.faktura_id
        WHERE p.faktura_id = ?
        ORDER BY p.id
        """,
        (faktura_id,),
    ).fetchall()


def _czas_proby(tekst: str) -> datetime:
    """Znacznik próby z bazy (UTC, z końcówką `Z`) jako czas świadomy strefy."""
    czas = datetime.fromisoformat(tekst.replace("Z", "+00:00"))
    return czas if czas.tzinfo is not None else czas.replace(tzinfo=timezone.utc)


def _wymagaj_zamykalnej_proby(proba: sqlite3.Row, faktura_id: int) -> None:
    """Ostatnia próba szkicu musi być otwarta albo zamknięta jako „nie doszła” (wynik `blad`). Inny wynik to odmowa,
    bo wtedy KSeF albo człowiek już ustalił stan faktury, a zamknięcie nie wolno go nadpisać."""
    if proba["srodowisko"] is None:
        raise KsefError(
            f"Próba id={proba['id']} nie ma środowiska, więc program nie wie, którego KSeF pytać. Nic nie zapisano.",
            kod="ksef.zamknij_szkic")
    if proba["zakonczono_ts"] is None or proba["wynik"] == ksef_proba.WYNIK_NIE_DOSZLA:
        return
    raise KsefError(
        f"Ostatnia próba faktury id={faktura_id} jest zamknięta z wynikiem {proba['wynik']!r}. Szkic zamyka się "
        "tylko po próbie bez wyniku albo zamkniętej jako „nie doszła”. Nic nie zapisano.",
        kod="ksef.zamknij_szkic")


def _zamknij_szkic_bez_proby(
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    uzasadnienie: str,
) -> WynikRozstrzygniecia:
    """Zamyka szkic, który nie był wysyłany do KSeF: bez logowania i bez pytania KSeF. Stan sprawdzany jest od nowa
    w tej samej transakcji, co zapis; każdy inny stan to odmowa bez zapisu."""
    with transakcja(conn):
        wiersz = conn.execute(
            "SELECT numer, status, nr_ksef, nabywca_nazwa FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
        if wiersz is None:
            raise KsefError(f"Faktura id={faktura_id} nie istnieje. Nic nie zapisano.", kod="ksef.zamknij_szkic")
        numer, status, nr_ksef, nabywca_nazwa = wiersz
        if conn.execute("SELECT 1 FROM proba_wysylki_ksef WHERE faktura_id = ? LIMIT 1", (faktura_id,)).fetchone():
            raise KsefError(
                f"Faktura {numer} ma próbę wysyłki, więc zamyka się po odpytaniu KSeF, a nie bez niego. Nic nie zapisano.",
                kod="ksef.zamknij_szkic")
        if status != "robocza" or nr_ksef is not None or nabywca_nazwa is None:
            raise KsefError(
                f"Faktura {numer} nie jest szkicem do zamknięcia bez wysyłki (status {status!r}, numer KSeF "
                f"{nr_ksef!r}, nabywca {'brak' if nabywca_nazwa is None else 'zapisany'}). Nic nie zapisano.",
                kod="ksef.zamknij_szkic")
        powod = f"Szkic {numer} zamknięto bez wysyłki do KSeF. Faktura nie jest w obrocie."
        cur = conn.execute(
            "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = ?, "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'robocza' AND nr_ksef IS NULL",
            (powod, faktura_id),
        )
        if not cur.rowcount:
            raise KsefError(f"Faktura {numer} nie jest już szkicem do zamknięcia. Nic nie zapisano.", kod="ksef.zamknij_szkic")
        dziennik.zapisz(
            conn,
            operacja="faktura_szkic_zamkniety",
            encja="faktura_sprzedazy",
            dane_przed={"status": "robocza", "proby": []},
            dane_po={
                "status": "odrzucona",
                "faktura_id": faktura_id,
                "numer": numer,
                "proba_id": None,
                "proby": [],
                "srodowisko": None,
                "sposob": "reczny",
                "powod": powod,
                "uzasadnienie": uzasadnienie.strip(),
            },
            encja_id=faktura_id,
        )
    return WynikRozstrzygniecia(
        proba_id=None,
        faktura_id=faktura_id,
        numer=numer,
        wynik="odrzucona",
        nr_ksef=None,
        powod=powod,
        reczne=True,
    )


def zamknij_szkic_nie_do_ponowienia(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    uzasadnienie: str,
    potwierdzono: bool = False,
    http: httpx.Client | None = None,
    teraz: datetime | None = None,
) -> WynikRozstrzygniecia:
    """Zamyka szkic jako `odrzucona` z powodem.

    Szkic bez próby wysyłki zamyka się bez pytania KSeF (`_zamknij_szkic_bez_proby`). Szkic po próbie bez wyniku,
    którego nie da się ponowić: przyjmuje szkic, którego ostatnia próba jest otwarta albo zamknięta jako „nie doszła”
    (wynik `blad`). Zamknięta próba zostaje nietknięta (wynik i czas z historii). Zmienia się status faktury i dochodzi
    wpis w dzienniku. Najpierw zapytanie KSeF o każdą próbę szkicu, bo każda mogła dojść. Znaleziona faktura, błąd albo
    brak odpowiedzi, a także karencja liczona od najwcześniejszej próby, to odmowa i nic nie zapisane. Świeży odczyt
    w transakcji sprawdza, że próby się nie zmieniły i nie powstała nowsza.
    """
    if not potwierdzono:
        raise KsefError(
            "Zamknięcie szkicu nie do ponowienia odrzuca fakturę, więc wymaga jawnego potwierdzenia "
            "(`--potwierdzam`).", kod="ksef.zamknij_szkic")
    if not uzasadnienie.strip():
        raise KsefError(
            "Zamknięcie szkicu wymaga uzasadnienia: co sprawdzono i dlaczego szkicu nie da się ponowić "
            "(`--uzasadnienie \"...\"`).", kod="ksef.zamknij_szkic")

    proby = _proby_szkicu(conn, faktura_id)
    if not proby:
        return _zamknij_szkic_bez_proby(conn, faktura_id, uzasadnienie=uzasadnienie)
    ostatnia = proby[-1]
    status_przed_pytaniem = ostatnia["status_faktury"]
    if status_przed_pytaniem == "offline":
        # Szkic offline nie jest wysyłany online, więc nie ma czego sprawdzać w KSeF. Zamknięcie go tu nie wchodzi:
        # faktura offline wymaga zastępczej, a nie zamknięcia szkicu.
        raise KsefError(
            f"Faktura {faktura_id} jest offline (dosyłka), a zamknięcie szkicu dotyczy tylko szkicu wysyłanego online. "
            "Nic nie zapisano. Jeśli ta faktura ma nie wejść do obrotu, potrzebna jest zastępcza: wystaw ją "
            "poleceniem `faktury wystaw ... --zastepuje NUMER` po odrzuceniu tej faktury.",
            kod="ksef.zamknij_szkic")
    for proba in proby:
        _wymagaj_zamykalnej_proby(proba, faktura_id)

    numer = ostatnia["numer"]
    srodowisko = ostatnia["srodowisko"]
    proba_id = int(ostatnia["id"])
    # Karencja i okno liczą się od najwcześniejszej próby: wtedy każda próba mieści się w jednym oknie zapytania.
    rozpoczeto_pierwsza = _czas_proby(proby[0]["rozpoczeto_ts"])
    teraz = teraz or datetime.now(timezone.utc)

    if any(ksef_proba.dostala_duplikat(p) for p in proby):
        # Duplikat (440) znaczy, że numer jest zajęty przez inny dokument. Brak faktury w metadanych tego nie zmienia,
        # więc szkic nie zamyka się jako odrzucony bez pytania KSeF.
        raise KsefError(
            f"Próba wysyłki szkicu {numer} dostała od KSeF duplikat (kod 440): numer jest zajęty przez inny dokument, "
            "więc szkicu nie wolno zamknąć jako odrzuconego. Rozstrzygnij próbę `ksef rozstrzygnij-recznie` albo "
            "zamknij numer `ksef odrzuc-numer-zajety`. Nic nie zapisano.",
            kod="ksef.zamknij_szkic")

    # Pytanie do KSeF tą samą drogą co `rozstrzygnij`: błąd albo brak odpowiedzi to odmowa, nigdy „nie doszła”.
    # Gdy szkic ma kilka prób, okno obejmuje każdą z nich, bo każda mogła dojść.
    wlasny_klient = http is None
    klient = http or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    faktury: list[dict[str, Any]] = []
    try:
        sesja = auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=klient, conn=conn)
        for proba in proby:
            czas = _czas_proby(proba["rozpoczeto_ts"])
            faktury += _zapytaj_o_nasze_faktury(
                klient,
                cfg.ksef_base_url(proba["srodowisko"]),
                sesja,
                czas - _OKNO_MARGINES,
                czas + _OKNO_MARGINES,
                conn,
            )
    except Exception as blad:
        raise KsefError(
            f"Nie udało się zapytać KSeF ({srodowisko}) o fakturę {numer}: {nazwa_bledu(blad)}: {blad}. "
            "Szkic zostaje bez zmian, bo bez pewnej odpowiedzi nie wolno go zamknąć.",
            kod="ksef.zamknij_szkic",
        ) from blad
    finally:
        if wlasny_klient:
            klient.close()

    dopasowania = _dopasuj(faktury, numer, cfg.firma_nip)
    if dopasowania:
        # Ten sam numer wraca z kilku okien (próby tej samej faktury leżą blisko siebie), więc każdy numer raz.
        numery_ksef = ", ".join(dict.fromkeys(str(m.get("ksefNumber")) for m in dopasowania))
        raise KsefError(
            f"KSeF zna fakturę {numer} (numer KSeF {numery_ksef}), więc nie wolno jej zamknąć jako odrzuconej: "
            "mogła dojść. Rozstrzygnij ją `ksef rozstrzygnij`, a nie zamykaj.", kod="ksef.zamknij_szkic")
    if teraz - rozpoczeto_pierwsza < KARENCJA_ROZSTRZYGANIA:
        minuty = int(KARENCJA_ROZSTRZYGANIA.total_seconds() // 60)
        raise KsefError(
            f"Od próby wysyłki faktury {numer} nie minęło {minuty} minut. KSeF udostępnia metadane z opóźnieniem, "
            "więc brak faktury jeszcze nie dowodzi, że nie doszła. Spróbuj później.", kod="ksef.zamknij_szkic")

    powod = (
        f"Szkic {numer} po próbie wysyłki bez wyniku, której nie da się ponowić. KSeF ({srodowisko}) nie zna faktury "
        f"w oknie ±{int(_OKNO_MARGINES.total_seconds() // 3600)} h wokół prób ({len(proby)}). "
        "Faktura nie jest w obrocie; zastępuje ją nowe wystawienie tej serii (`--zastepuje`)."
    )
    with transakcja(conn):
        # Świeży odczyt W transakcji: między odpytaniem a zapisem mogła powstać nowsza próba, zamknąć się próba,
        # albo nadać się numer KSeF. Każda z tych zmian to odmowa, bo odpowiedź KSeF dotyczyła innego stanu.
        swieze = _proby_szkicu(conn, faktura_id)
        if [p["id"] for p in swieze] != [p["id"] for p in proby]:
            raise KsefError(
                f"Faktura {numer} dostała nową próbę wysyłki w czasie zapytania do KSeF. Odpowiedź dotyczy innego "
                "stanu, więc nic nie zapisano. Sprawdź próby (`python -m eliczydlo ksef proby`) i powtórz zamknięcie.",
                kod="ksef.zamknij_szkic")
        for stara, swieza in zip(proby, swieze):
            if (stara["zakonczono_ts"], stara["wynik"]) != (swieza["zakonczono_ts"], swieza["wynik"]):
                raise KsefError(
                    f"Próba id={swieza['id']} faktury {numer} zmieniła stan w czasie zapytania do KSeF. Nic nie zapisano.",
                    kod="ksef.zamknij_szkic")
        swiezy_status = conn.execute(
            "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
        ).fetchone()
        if swiezy_status[1] is not None:
            raise KsefError(
                f"Faktura {numer} dostała numer KSeF w czasie zapytania. Nic nie zapisano.", kod="ksef.zamknij_szkic")
        if swiezy_status[0] != "robocza":
            raise KsefError(
                f"Faktura {numer} ma status {swiezy_status[0]!r}, a zamknąć można tylko szkic 'robocza'. Nic nie zapisano.",
                kod="ksef.zamknij_szkic")
        dane_przed = {
            "status": "robocza",
            "proby": [{"proba_id": int(p["id"]), "wynik": p["wynik"]} for p in proby],
        }
        cur = conn.execute(
            "UPDATE faktura_sprzedazy SET status = 'odrzucona', powod_odrzucenia = ?, "
            "zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE id = ? AND status = 'robocza' AND nr_ksef IS NULL",
            (powod, faktura_id),
        )
        if not cur.rowcount:
            raise KsefError(f"Faktura {numer} nie jest już szkicem do zamknięcia. Nic nie zapisano.", kod="ksef.zamknij_szkic")
        # Zamknięta próba „nie doszła” zostaje jak była. Zamyka się tylko otwarta próba (ostatnia, jeśli jest otwarta).
        if proby[-1]["zakonczono_ts"] is None:
            cur = conn.execute(
                "UPDATE proba_wysylki_ksef SET zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
                "wynik = 'odrzucona', szczegoly = ? WHERE id = ? AND zakonczono_ts IS NULL",
                (f"{powod} | uzasadnienie: {uzasadnienie.strip()}", proba_id),
            )
            if not cur.rowcount:
                raise KsefError(f"Próba id={proba_id} nie jest już otwarta. Nic nie zapisano.", kod="ksef.zamknij_szkic")
        dziennik.zapisz(
            conn,
            operacja="faktura_szkic_zamkniety",
            encja="faktura_sprzedazy",
            dane_przed=dane_przed,
            dane_po={
                "status": "odrzucona",
                "faktura_id": faktura_id,
                "numer": numer,
                "proba_id": proba_id,
                "proby": [int(p["id"]) for p in proby],
                "srodowisko": srodowisko,
                "sposob": "reczny",
                "powod": powod,
                "uzasadnienie": uzasadnienie.strip(),
            },
            encja_id=faktura_id,
        )
    return WynikRozstrzygniecia(
        proba_id=proba_id,
        faktura_id=faktura_id,
        numer=numer,
        wynik="odrzucona",
        nr_ksef=None,
        powod=powod,
        reczne=True,
    )


#: Fragment SQL: faktura zamknięta jako szkic bez próby wysyłki. Wpis `faktura_szkic_zamkniety` z `proba_id` null
#: powstaje tylko przy zamknięciu bez żadnej próby; po próbie `proba_id` jest liczbą. Odczyt idzie z dziennika, nie
#: z powodu: powód to zdanie programu, a status `odrzucona` ma też faktura odrzucona przez KSeF.
_SQL_ZAMKNIETY_BEZ_PROBY = (
    "EXISTS (SELECT 1 FROM dziennik_zdarzen AS d WHERE d.operacja = 'faktura_szkic_zamkniety' "
    "AND d.encja = 'faktura_sprzedazy' AND d.encja_id = {kolumna} AND json_extract(d.dane_po, '$.proba_id') IS NULL)"
)


def warunek_zamkniety_bez_proby(kolumna_id: str) -> str:
    """Warunek SQL dla faktury o id z `kolumna_id` (np. `faktura_sprzedazy.id` albo `f.id`): szkic zamknięty bez próby."""
    return _SQL_ZAMKNIETY_BEZ_PROBY.format(kolumna=kolumna_id)


def zamknieto_szkic(conn: sqlite3.Connection, faktura_id: int) -> bool:
    """Czy faktura dostała status `odrzucona` przez `zamknij_szkic_nie_do_ponowienia`, po próbie albo bez niej.

    Rozróżnia po wpisie dziennika `faktura_szkic_zamkniety` tej faktury. Treść powodu nie decyduje: oba przypadki
    mają status `odrzucona`, a powód zamknięcia to zdanie programu, nie odpowiedź urzędu."""
    return (
        conn.execute(
            "SELECT 1 FROM dziennik_zdarzen WHERE operacja = 'faktura_szkic_zamkniety' "
            "AND encja = 'faktura_sprzedazy' AND encja_id = ? LIMIT 1",
            (faktura_id,),
        ).fetchone()
        is not None
    )


def przyjmij_nr_ksef_z_sesji(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    faktura_id: int,
    *,
    http: httpx.Client | None = None,
) -> str | None:
    """Pyta KSeF o numer faktury `wyslana` w jej sesji (`ksef_session_ref`).

    Gdy KSeF numer zna, zapisuje go tak samo jak rozstrzygnięcie „doszła”
    (status `przyjeta`, numer KSeF w fakturze i w dokumentach) i zwraca go.
    Gdy nie zna albo pasuje więcej niż jeden numer, zwraca `None` i nic nie zapisuje:
    brak numeru nie dowodzi, że faktura nie doszła, więc wznowienie planu go nie cofa.
    Numer bierze się tylko z pozycji o skrócie naszego XML, nigdy z kolejności listy.
    Awaria rozmowy idzie wyjątkiem, a stan zostaje nietknięty."""
    skrot_xml = _skrot_xml_faktury(conn, faktura_id)
    if skrot_xml is None:
        raise KsefError(
            f"Faktura id={faktura_id} nie ma pliku XML, więc nie da się sprawdzić jej skrótu w sesji.",
            kod="ksef.brak_xml",
        )
    wiersz = conn.execute(
        "SELECT f.ksef_session_ref, p.srodowisko FROM faktura_sprzedazy AS f "
        "LEFT JOIN proba_wysylki_ksef AS p ON p.faktura_id = f.id "
        "WHERE f.id = ? ORDER BY p.id DESC LIMIT 1",
        (faktura_id,),
    ).fetchone()
    if wiersz is None or not wiersz[0] or not wiersz[1]:
        raise KsefError(
            f"Faktura id={faktura_id} nie ma zapisanej sesji wysyłki, więc nie ma "
            "jak zapytać KSeF o numer.",
            kod="ksef.brak_sesji",
        )
    session_ref, srodowisko = wiersz[0], wiersz[1]
    wlasny_klient = http is None
    klient = http or httpx.Client(timeout=_HTTP_TIMEOUT_S)
    try:
        sesja = auth.uwierzytelnij(cfg, srodowisko=srodowisko, client=klient, conn=conn)
        nr_ksef = ksef_wyslij.nr_ksef_z_sesji(
            klient, cfg.ksef_base_url(srodowisko), sesja, session_ref, conn, skrot_xml=skrot_xml,
            przy_bledzie_http=True,
        )
    except httpx.TransportError as blad:
        # Brak sieci nie dowodzi niczego: numer nie jest znany, więc faktura nie jest
        # ani zaksięgowana, ani odrzucona. Wyjątek domenowy, który CLI pokazuje jako ODMOWA.
        raise KsefError(
            f"Nie udało się zapytać KSeF o numer faktury id={faktura_id} w sesji: {blad}. "
            "Stan faktury nietknięty; ponów pobranie, gdy połączenie wróci.",
            kod="ksef.niedostepny_w_sesji",
        ) from blad
    finally:
        if wlasny_klient:
            klient.close()
    if nr_ksef is None:
        return None
    zapisz_nr_ksef_wyslanej(
        conn, faktura_id, nr_ksef,
        operacja="faktura_nr_ksef_z_sesji",
        dane_po={"faktura_id": faktura_id, "nr_ksef": nr_ksef, "session_ref": session_ref},
        szczegoly_proby="numer KSeF z sesji",
    )
    return nr_ksef


def zapisz_nr_ksef_wyslanej(
    conn: sqlite3.Connection,
    faktura_id: int,
    nr_ksef: str,
    *,
    operacja: str,
    dane_po: dict[str, object],
    szczegoly_proby: str,
) -> None:
    """Zapis numeru KSeF faktury `wyslana` bez numeru: status `przyjeta`, numer w fakturze i w dokumentach oraz wpis
    w dzienniku. Wspólny dla pobrania z sesji i ręcznego wpisu, żeby oba zostawiały ten sam stan. Warunek
    `nr_ksef IS NULL` chroni przed nadpisaniem numeru, który wpisał ktoś inny po odczycie."""
    with transakcja(conn):
        cur = conn.execute(
            """
            UPDATE faktura_sprzedazy SET
                status = 'przyjeta', nr_ksef = ?,
                zaktualizowano_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ? AND status = 'wyslana' AND nr_ksef IS NULL
            """,
            (nr_ksef, faktura_id),
        )
        if not cur.rowcount:
            raise KsefError(
                f"Faktura id={faktura_id} nie jest w stanie `wyslana` bez numeru KSeF, więc numer "
                "KSeF nie został zapisany.",
                kod="ksef.rozstrzygnij",
            )
        dokumenty_model.ustaw_nr_ksef(
            conn, encja_typ="faktura_sprzedazy", encja_id=faktura_id, nr_ksef=nr_ksef
        )
        # Przerwana próba wysyłki zostaje po zapisie numeru otwarta, a worker i lista przerwanych wysyłek biorą ją do
        # ponowienia. Numer już jest w fakturze, więc próba zamyka się tym samym numerem, bez wywołania KSeF.
        conn.execute(
            """
            UPDATE proba_wysylki_ksef SET
                zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                wynik = 'przyjeta', nr_ksef = ?, szczegoly = ?
            WHERE faktura_id = ? AND zakonczono_ts IS NULL
            """,
            (nr_ksef, szczegoly_proby, faktura_id),
        )
        dziennik.zapisz(conn, operacja=operacja, encja="faktura_sprzedazy", dane_po=dane_po)


def wpisz_nr_ksef_reczny(conn: sqlite3.Connection, faktura_id: int, nr_ksef: str) -> str:
    """Ręczny wpis numeru KSeF, który człowiek przepisał z aplikacji KSeF albo z UPO, dla faktury `wyslana` bez numeru.

    Odmawia przed jakimkolwiek zapisem: gdy faktury nie ma, nie jest `wyslana`, już ma numer, numer nie przechodzi
    kontroli formatu i sumy dla NIP sprzedawcy albo numer należy do innej faktury. Program nie zgaduje numeru i nie
    poprawia przepisanego znaku. Zwraca numer po zapisie."""
    nr = nr_ksef.strip()
    wiersz = conn.execute(
        "SELECT numer, status, nr_ksef, sprzedawca_nip FROM faktura_sprzedazy WHERE id = ?", (faktura_id,)
    ).fetchone()
    if wiersz is None:
        raise KsefError(f"Nie ma faktury sprzedaży id={faktura_id}.", kod="ksef.wpisz_nr_brak_faktury")
    numer, status, obecny_nr, nip = wiersz[0], wiersz[1], wiersz[2], wiersz[3]
    if status != "wyslana":
        raise KsefError(
            f"Faktura {numer} ma status „{status}”. Ręcznie wpisuje się numer tylko dla faktury wysłanej bez numeru "
            "KSeF; numer z sesji daje `ksef pull`.",
            kod="ksef.wpisz_nr_stan",
        )
    if obecny_nr:
        raise KsefError(
            f"Faktura {numer} ma już numer KSeF {obecny_nr}. Ręczny wpis go nie zmienia.",
            kod="ksef.wpisz_nr_juz_jest",
        )
    powod = blad_numeru_ksef(nr, nip)
    if powod is not None:
        raise KsefError(
            f"„{nr}” nie jest numerem KSeF tej faktury: {powod}. Przepisz numer dokładnie z aplikacji KSeF albo z UPO.",
            kod="ksef.wpisz_nr_bledny",
        )
    inna = conn.execute(
        "SELECT id, numer FROM faktura_sprzedazy WHERE nr_ksef = ? AND id <> ?", (nr, faktura_id)
    ).fetchone()
    if inna is not None:
        raise KsefError(
            f"Numer {nr} ma już faktura {inna[1]} (id={inna[0]}). Jeden numer KSeF należy do jednej faktury.",
            kod="ksef.wpisz_nr_zajety",
        )
    zapisz_nr_ksef_wyslanej(
        conn, faktura_id, nr,
        operacja="faktura_nr_ksef_reczny",
        dane_po={"faktura_id": faktura_id, "nr_ksef": nr, "zrodlo": "reczny_wpis"},
        szczegoly_proby="numer KSeF wpisany ręcznie przez człowieka po sprawdzeniu w aplikacji KSeF",
    )
    return nr


def rozstrzygnij_recznie(
    conn: sqlite3.Connection,
    proba_id: int,
    *,
    doszla: bool,
    uzasadnienie: str,
    nr_ksef: str | None = None,
    potwierdzono: bool = False,
) -> WynikRozstrzygniecia:
    """Zapisuje to, co człowiek zastał w aplikacji KSeF — droga awaryjna
    na wypadek, gdy KSeF nie odpowiada, a termin goni.

    To jest DECYZJA CZŁOWIEKA, nie ustalenie programu, i tak zostaje
    zapisana: osobna operacja w dzienniku
    (`faktura_proba_rozstrzygnieta_recznie`), pole `sposob: "reczny"` i
    `uzasadnienie` przepisane wprost. `potwierdzono` musi przyjść jawnie —
    bez niego funkcja odmawia, żeby ta ścieżka nie dała się wywołać
    „przy okazji"."""
    if not potwierdzono:
        raise KsefError(
            "Ręczne rozstrzygnięcie zmienia stan faktury na podstawie tego, co "
            "widziałeś w KSeF, a nie tego, co program sprawdził. Wymaga jawnego "
            "potwierdzenia (`--potwierdzam`).", kod="ksef.rozstrzygnij")
    if not uzasadnienie.strip():
        raise KsefError(
            "Ręczne rozstrzygnięcie wymaga uzasadnienia — co dokładnie "
            "sprawdziłeś i gdzie (`--uzasadnienie \"...\"`). To jedyny ślad, "
            "na jakim ktoś kiedyś odtworzy tę decyzję.", kod="ksef.rozstrzygnij")

    proba = wczytaj_probe(conn, proba_id)

    if not doszla and (nr_ksef or "").strip():
        # Numer KSeF przy „nie doszła” to sprzeczność w danych człowieka. Cicha zmiana na „nie doszła”
        # zamknęłaby próbę, a ponowna wysyłka dałaby drugą fakturę w KSeF, więc odmowa przed zapisem.
        raise KsefError(
            f"Faktura {proba['numer']} ma podany numer KSeF, a rozstrzygnięcie mówi, że NIE doszła. "
            "Podaj albo `--doszla` z numerem, albo numer KSeF usuń.", kod="ksef.rozstrzygnij")
    if doszla and not (nr_ksef or "").strip():
        raise KsefError(
            f"Uznanie faktury {proba['numer']} za wysłaną wymaga numeru KSeF "
            "(`--nr-ksef`) — bez niego program zapisałby status „przyjęta” bez "
            "dowodu, a numer i tak jest potrzebny w kolumnie 3 KPIR.", kod="ksef.rozstrzygnij")
    if doszla and nr_ksef:
        powod = blad_numeru_ksef(nr_ksef.strip(), proba["sprzedawca_nip"])
        if powod is not None:
            # Numer trafia do JPK i do KPiR, a zapisanego numeru żadne polecenie już nie poprawia.
            raise KsefError(
                f"„{nr_ksef.strip()}” nie jest numerem KSeF tej faktury: {powod}. "
                "Przepisz numer dokładnie z aplikacji KSeF albo z UPO.",
                kod="ksef.rozstrzygnij")

    return _zamknij(
        conn,
        proba,
        doszla=doszla,
        nr_ksef=nr_ksef.strip() if doszla and nr_ksef else None,
        powod=(
            "Rozstrzygnięcie ręczne: człowiek sprawdził stan faktury "
            f"{proba['numer']} po stronie KSeF i zapisał, że "
            + ("doszła." if doszla else "nie doszła.")
        ),
        reczne=True,
        uzasadnienie=uzasadnienie.strip(),
    )
