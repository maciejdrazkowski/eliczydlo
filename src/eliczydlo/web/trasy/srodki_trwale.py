"""Ekran „Środki trwałe” + dialogi środków trwałych (odpowiednik
`gui/screens/srodki_trwale.py` i `gui/dialogi_srodki_trwale.py`).

Ewidencja (`polecenia.pobierz_srodki_trwale`), plan odpisów wybranego
składnika (`pobierz_plan_odpisow`) i cztery operacje: przyjęcie do
ewidencji, zaksięgowanie odpisu, zbycie składnika, uzupełnienie metadanych
JPK_ST. Strona niczego nie liczy: kwoty, odpisy i netto przychodzą z
adaptera, a tor księgowy odpisu wybiera adapter `zaksieguj_odpis`
(KPiR: kolumna 15; księgi handlowe: dekret Wn 400 / Ma 070) — wynik ma
więc jeden z dwóch kształtów i strona nazywa ślad, który naprawdę powstał
(ta sama zasada co `_slad_odpisu` w oknie).

Odpis i zbycie są NIEODWRACALNE (ewidencja nie zna cofania): pisemne
potwierdzenie (`ODPIS RRRR-MM`, `ZBYCIE SKLADNIKA <id>`) i jednorazowy
token operacji. Przyjęcie i metadane JPK_ST: sam token.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from eliczydlo.bledy import KolejkaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core.kwoty import formatuj_procent, parsuj_kwote, parsuj_procent
from eliczydlo.klienci import polecenia
from eliczydlo.kpir.srodki_trwale import (
    POWODY_INNEGO_ZBYCIA,
    PRZYCZYNY_ZBYCIA,
    OPISY_RODZAJOW_WNIP,
    RODZAJE_SKLADNIKA,
    KATEGORIE_SAMOCHODU,
    SAMOCHOD_NIEOSOBOWY,
    RODZAJE_STAWKI,
    podstawa_limitu_samochodu,
    SPOSOBY_NABYCIA,
    opis_zapisu_zbycia,
)
from eliczydlo.uslugi import kolejka
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.web import operacje
from eliczydlo.web.ekrany import (

    Ekran,
    Kolumna,
    KontekstEkranu,
    otworz,
    sprawdz_potwierdzenie,
    strona_ekranu,
)
from eliczydlo.web.formaty import kwota, kwota_lub_tekst
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_wyniku_pliku
from eliczydlo.web.formularz_faktury import limity_samochodu_wybor
from eliczydlo.web.okres import okres_z_napisu
from eliczydlo.web.trasy.zadania import widok_zadania
from eliczydlo.web.wynik_strony import widok_wyniku

router = APIRouter()
EKRAN = Ekran(klucz="srodki_trwale", sciezka="/srodki-trwale", pokrywa=("dialogi_srodki_trwale",))

_KOLUMNY = (
    Kolumna("nazwa", "Nazwa"),
    Kolumna("kst", "KŚT"),
    Kolumna("data", "Data przyjęcia"),
    Kolumna("wartosc", "Wartość początkowa", liczba=True),
    Kolumna("metoda", "Metoda"),
    Kolumna("stawka", "Stawka roczna", liczba=True),
    Kolumna("odpis", "Odpis miesięczny", liczba=True),
    Kolumna("odpisy", "Dotychczasowe odpisy", liczba=True),
    Kolumna("netto", "Wartość netto", liczba=True),
    Kolumna("zbycie", "Zbycie"),
)
_KOLUMNY_PLANU = (
    Kolumna("miesiac", "Miesiąc"),
    Kolumna("kwota", "Odpis", liczba=True),
    Kolumna("stan", "Księga"),
)


def _id(napis: str | None) -> int | None:
    if napis is None or not napis.strip():
        return None
    if not napis.strip().isdigit():
        raise HTTPException(status_code=400, detail=f"Zły numer środka trwałego: {napis!r}.")
    return int(napis)


def _data(napis: str, pole: str) -> date:
    try:
        return date.fromisoformat(napis.strip())
    except ValueError as blad:
        raise HTTPException(status_code=400, detail=f"{pole}: oczekiwano RRRR-MM-DD, jest {napis!r}.") from blad


def _kwota(napis: str, pole: str) -> Any:
    try:
        return parsuj_kwote(napis)
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"{pole}: {blad}") from blad


def _slad_odpisu(wynik: Any) -> str:
    """Nazywa ślad, który powstał: wpis KPiR albo dekret księgi (po
    KSZTAŁCIE wyniku adaptera, nie po torze — tor wybrał adapter)."""
    wpis_kpir = getattr(wynik, "kpir_wpis_id", None)
    if wpis_kpir is not None:
        return f"Wpis w księdze: kpir_wpis id={wpis_kpir}."
    return (
        f"Dekret {wynik.dekret_id}: Wn 400, Ma {wynik.konto_umorzenia} — "
        f"{kwota(wynik.kwota)} za {wynik.miesiac}. Bez wpisu w KPiR."
    )


def _naprawa_limitu(kon: KontekstEkranu, srodek: int, kontekst: Any) -> dict[str, Any] | None:
    """Podgląd naprawy nkup z limitu na karcie składnika: czysty odczyt usługi, który niczego nie zapisuje. Składnik
    bez napędu albo spoza samochodów osobowych nie ma naprawy, więc karty nie pokazuje. Pozostałe odmowy usługi
    są treścią sekcji, a strona nie liczy nic sama."""
    try:
        plan = polecenia.plan_naprawy_limitu_samochodu(kon.cfg, kon.conn, kontekst=kontekst, srodek_trwaly_id=srodek)
    except (KsiegiError, NieprawidloweDaneError) as blad:
        if getattr(blad, "kod", "") in ("ksiegi.naped_brak", "ksiegi.nie_samochod_osobowy"):
            return None
        return {"tekst": str(blad), "kod": "", "mozna": False, "token": operacje.nowy_token()}
    return {"tekst": plan.tekst, "kod": plan.kod, "mozna": bool(plan.naprawy), "token": operacje.nowy_token()}


def _widok(kon: KontekstEkranu, wybrany: int | None, *, wynik: dict[str, str] | None = None) -> dict[str, Any]:
    kontekst = kon.kontekst("środki trwałe: odczyt")
    srodki = polecenia.pobierz_srodki_trwale(kon.cfg, kon.conn, kontekst=kontekst)
    wiersze = [
        {
            "nazwa": s.nazwa,
            "kst": s.kst,
            "data": s.data_przyjecia,
            "wartosc": kwota(s.wartosc_poczatkowa),
            "metoda": s.metoda_amortyzacji,
            "stawka": formatuj_procent(s.stawka_amortyzacji_roczna),
            "odpis": kwota(s.odpis_miesieczny),
            "odpisy": kwota(s.dotychczasowe_odpisy),
            "netto": kwota(s.wartosc_netto),
            "zbycie": s.data_zbycia or "",
        }
        for s in srodki
    ]
    # Ewidencja środków trwałych to KPiR, czyli tor PIT (JDG), więc limity PIT.
    kategorie_samochodu = limity_samochodu_wybor(kon.teraz.date(), False, dopisek_przed_2026=True)
    widok: dict[str, Any] = {
        "wynik": wynik,
        "kolumny": _KOLUMNY,
        "wiersze": wiersze,
        "wybor": [{"id": str(s.id), "etykieta": f"{s.nazwa} ({s.kst}), przyjęty {s.data_przyjecia}"} for s in srodki],
        "wpisy_faktur": [
            {
                "id": str(w.id),
                "etykieta": f"{w.miesiac} · {w.dowod or 'bez numeru'} · {w.zrodlo} · {w.opis} · dostępne {kwota(w.dostepny)} zł",
            }
            for w in polecenia.pobierz_wpisy_faktur_do_zbycia(kon.cfg, kon.conn, kontekst=kontekst)
        ],
        "faktury": polecenia.faktury_zakupu_do_przyjecia_srodka(
            kon.cfg, kon.conn, kontekst=kontekst
        ),
        "wybrany": None,
        "plan": [],
        "kolumny_planu": _KOLUMNY_PLANU,
        "token_przyjecia": operacje.nowy_token(),
        "token_nie_srodek": operacje.nowy_token(),
        "token_odpisu": operacje.nowy_token(),
        "token_storna_odpisu": operacje.nowy_token(),
        "token_samochodu": operacje.nowy_token(),
        "token_zbycia": operacje.nowy_token(),
        "token_stawki": operacje.nowy_token(),
        "token_jpk": operacje.nowy_token(),
        "token_wyposazenie": operacje.nowy_token(),
        # Ewidencja wyposażenia towarzyszy KPiR, więc spółka na księgach handlowych jej nie widzi.
        "pokaz_wyposazenie": not prowadzi_ksiegi_handlowe(kon.cfg),
        # Storno odpisu to tor KPiR. Na księgach handlowych usługa zawsze odmawia, więc formularza nie ma.
        "pokaz_storno": not prowadzi_ksiegi_handlowe(kon.cfg),
        # Odpisy sprzed programu to pola KPiR. Spółka na księgach handlowych ich nie podaje, bo usługa je odrzuca.
        "pokaz_odpisy_przed": not prowadzi_ksiegi_handlowe(kon.cfg),
        "podstawa_limitu_samochodu": podstawa_limitu_samochodu(prowadzi_ksiegi_handlowe(kon.cfg)),
        "wyposazenie": [
            {"id": str(w.id), "nazwa": w.nazwa, "data_przyjecia": w.data_przyjecia or "", "cena": str(w.cena_nabycia)}
            for w in polecenia.lista_wyposazenia(kon.cfg, kon.conn, kontekst=kontekst)
        ],
        "przyczyny": [{"kod": k, "opis": o} for k, o in PRZYCZYNY_ZBYCIA.items()],
        "powody_innego": [{"kod": k, "opis": o} for k, o in POWODY_INNEGO_ZBYCIA.items()],
        "rodzaje": [{"kod": k, "opis": o} for k, o in RODZAJE_SKLADNIKA.items()],
        "rodzaje_przyjecia": [("", "bez podanego rodzaju (środek trwały)"), *RODZAJE_SKLADNIKA.items()],
        "rodzaje_wnip": [("", "nie dotyczy"), *OPISY_RODZAJOW_WNIP.items()],
        "sposoby": [{"kod": k, "opis": o} for k, o in SPOSOBY_NABYCIA.items()],
        "przypadki_stawki": [{"kod": p.kod, "opis": p.opis} for p in polecenia.przypadki_podwyzszenia_stawki()],
        "limity_samochodu": [
            *kategorie_samochodu,
            ("nie_osobowy", "KŚT 745: samochód elektryczny inny niż osobowy"),
        ],
        # Uzupełnienie: JDG podaje lit. a–c albo „nie_osobowy”, spółka tylko „nie_osobowy” (usługa odmawia lit. a–c
        # na torze spółki, bo jej limit liczy się z napędu i emisji).
        "limity_kategorii_samochodu": [
            *(kategorie_samochodu if not prowadzi_ksiegi_handlowe(kon.cfg) else ()),
            (SAMOCHOD_NIEOSOBOWY, "KŚT 745: samochód elektryczny inny niż osobowy"),
        ],
    }
    cel = next((s for s in srodki if s.id == wybrany), None)
    if wybrany is not None and cel is None:
        raise HTTPException(status_code=404, detail="Nie ma takiego środka trwałego.")
    if cel is not None:
        plan = polecenia.pobierz_plan_odpisow(kon.cfg, kon.conn, cel.id, kontekst=kontekst)
        # Karta pokazuje następną ratę do zaksięgowania z jej miesiącem. Pierwsza rata planu to miesiąc,
        # który bywa już zaksięgowany, więc nie nadaje się na sugestię przy księgowaniu.
        nastepna = next((p for p in plan if not p.zaksiegowany), None)
        brak_raty = "wszystkie raty zaksięgowane" if plan else "brak raty w planie"
        # Napęd i CO2 są danymi samochodu osobowego tylko w księgach handlowych (CIT, art. 16 ust. 1 pkt 4).
        # Tor rozstrzyga tu strona, a o tym, czy składnik przyjmuje napęd i co o nim napisać, rozstrzyga usługa.
        przypis_napedu = (
            polecenia.przypis_naped_samochodu(kon.conn, cel.id) if prowadzi_ksiegi_handlowe(kon.cfg) else None
        )
        widok["wybrany"] = {
            "id": str(cel.id),
            "nazwa": cel.nazwa,
            "odpis_miesieczny": kwota_lub_tekst(nastepna.kwota if nastepna else None, brak_raty),
            "miesiac_odpisu": nastepna.miesiac if nastepna else "",
            "zbyty": cel.data_zbycia is not None,
            "data_zbycia": cel.data_zbycia or "",
            "fraza_zbycia": f"ZBYCIE SKLADNIKA {cel.id}",
            "pokaz_naped_samochodu": przypis_napedu is not None,
            "przypis_naped_samochodu": przypis_napedu or "",
        }
        # Naprawa limitu odpisów samochodu to tor spółki, jak napis i „Dane samochodu”.
        widok["wybrany"]["naprawa"] = (
            _naprawa_limitu(kon, cel.id, kontekst) if prowadzi_ksiegi_handlowe(kon.cfg) else None
        )
        widok["plan"] = [
            {
                "miesiac": p.miesiac,
                "kwota": kwota(p.kwota),
                "stan": "zaksięgowany" if p.zaksiegowany else "zaplanowany",
            }
            for p in plan
        ]
    return widok


def _strona(
    request: Request,
    kon: KontekstEkranu,
    wybrany: int | None,
    *,
    wynik: dict[str, str] | None = None,
    status: int = 200,
    zadanie: dict[str, Any] | None = None,
) -> Response:
    """`zadanie`: fragment `_zadanie.html` zleconej operacji, który odpytuje `/zadania/{token}`,
    dopóki worker nie skończy (np. przyjęcie jednorazowe z kursem z sieci)."""
    widok = _widok(kon, wybrany, wynik=wynik)
    widok["zadanie"] = zadanie
    widok["token_eksportu"] = operacje.nowy_token()
    return strona_ekranu(request, kon, "srodki_trwale/strona.html", widok, status=status)


@router.get(EKRAN.sciezka)
def srodki_trwale(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon, _id(request.query_params.get("id")))


@router.post("/srodki-trwale/eksport")
def eksport(request: Request, token_operacji: str = Form("")) -> Response:
    """Ewidencja środków trwałych do `srodki-trwale.csv`: ta sama usługa co `srodki-trwale eksportuj` i okno."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            sciezka = polecenia.eksportuj_srodki_trwale(
                kon.cfg, kon.conn, kontekst=kon.kontekst("strona: eksport środków trwałych")
            )
            if sciezka is None:
                return {"blad": "Brak środków trwałych w bazie — nic do wyeksportowania."}
            return {"plik": str(sciezka)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_eksport",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return odpowiedz_wyniku_pliku(request, wynik, stan, "Eksport środków trwałych", dozwolone_korzenie(kon.cfg))


@router.post("/srodki-trwale/przyjmij")
def przyjmij(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    kst: str = Form(""),
    data_przyjecia: str = Form(""),
    wartosc_poczatkowa: str = Form(""),
    stawka: str = Form(""),
    faktura_zakupu: str = Form(""),
    metoda: str = Form("liniowa"),
    kategoria_samochodu: str = Form(""),
    uzywany: str = Form(""),
    potwierdzam_uprawnienie_jednorazowe: str = Form(""),
    rodzaj_stawki: str = Form(""),
    potwierdzam_niemieszkalny: str = Form(""),
    potwierdzam_placowke: str = Form(""),
    rodzaj_skladnika: str = Form(""),
    rodzaj_wnip: str = Form(""),
    odpisy_przed_programem: str = Form(""),
    odpisy_przed_programem_do: str = Form(""),
    odpisy_przed_programem_zaliczone: str = Form(""),
) -> Response:
    nazwa, kst = nazwa.strip(), kst.strip()
    faktura_id = _id(faktura_zakupu)
    if not nazwa:
        raise HTTPException(status_code=400, detail="Podaj nazwę środka trwałego.")
    if not kst:
        raise HTTPException(status_code=400, detail="Podaj symbol KŚT.")
    data = _data(data_przyjecia, "Data przyjęcia")
    wartosc = _kwota(wartosc_poczatkowa, "Wartość początkowa")
    odpisy_przed = _kwota(odpisy_przed_programem, "Odpisy sprzed programu") if odpisy_przed_programem.strip() else None
    odpisy_przed_do = odpisy_przed_programem_do.strip() or None
    zaliczone = _kwota(odpisy_przed_programem_zaliczone, "Zaliczone do kosztów") if odpisy_przed_programem_zaliczone.strip() else None
    try:
        # Pusta stawka znaczy: stawka z Wykazu stawek dla KŚT (art. 22i).
        ulamek = parsuj_procent(stawka) if stawka.strip() else None
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=f"Stawka amortyzacji roczna: {blad}") from blad
    rodzaj = rodzaj_stawki.strip() or None
    rodzaj_skladnika_wybor = rodzaj_skladnika.strip() or None
    if rodzaj_skladnika_wybor is not None and rodzaj_skladnika_wybor not in RODZAJE_SKLADNIKA:
        raise HTTPException(status_code=400, detail="Wybierz rodzaj składnika z listy.")
    rodzaj_wnip_wybor = rodzaj_wnip.strip() or None
    if rodzaj_wnip_wybor is not None and rodzaj_wnip_wybor not in OPISY_RODZAJOW_WNIP:
        raise HTTPException(status_code=400, detail="Wybierz rodzaj WNiP z listy.")
    if rodzaj is not None and rodzaj not in RODZAJE_STAWKI:
        raise HTTPException(status_code=400, detail="Wybierz rodzaj stawki z listy.")
    if rodzaj is not None and metoda == "jednorazowa":
        raise HTTPException(
            status_code=400,
            detail="Rodzaj stawki dotyczy stawki podanej wprost przy środku liniowym, nie odpisie jednorazowym.",
        )
    if metoda == "jednorazowa":
        # Limit z kursu euro z NBP (art. 22k ust. 12) idzie z sieci, a strona sieci nie ma:
        # przyjęcie zleca się workerowi (ta sama funkcja co CLI). Odmowa limitu i brak kursu
        # wychodzą jako stan zadania, nie jako odpowiedź strony. Brak potwierdzenia uprawnienia
        # odmawia strona od razu, bez zlecenia: worker by tylko zapisał błąd, którego nikt nie zobaczy.
        token = operacje.sprawdz_token(token_operacji)
        with otworz(request, EKRAN) as kon:
            if not potwierdzam_uprawnienie_jednorazowe:
                return _strona(
                    request, kon, None,
                    wynik={
                        "rodzaj": "blad",
                        "tytul": "Przyjęcie środka trwałego",
                        "tekst": (
                            "Jednorazowy odpis wymaga potwierdzenia uprawnienia (art. 22k ust. 7 ustawy o PIT): "
                            "rozpoczęcia działalności albo statusu małego podatnika. Zaznacz to potwierdzenie."
                        ),
                        "powtorka": "",
                    },
                    status=400,
                )
            try:
                zadanie = kolejka.zlec(
                    kon.conn,
                    token,
                    "srodek_przyjmij",
                    {
                        "nazwa": nazwa,
                        "kst": kst,
                        "data_przyjecia": data.isoformat(),
                        "wartosc_poczatkowa": format(wartosc, "f"),
                        "stawka_amortyzacji_roczna": stawka.strip() or None,
                        "faktura_zakupu_id": faktura_id,
                        "metoda": metoda,
                        "kategoria_samochodu": kategoria_samochodu or None,
                        "uzywany": bool(uzywany),
                        "uprawnienie_jednorazowe": bool(potwierdzam_uprawnienie_jednorazowe),
                        "potwierdzam_niemieszkalny": bool(potwierdzam_niemieszkalny),
                        "potwierdzam_placowke": bool(potwierdzam_placowke),
                        "rodzaj_skladnika": rodzaj_skladnika_wybor,
                        "rodzaj_wnip": rodzaj_wnip_wybor,
                        "odpisy_przed_programem": None if odpisy_przed is None else format(odpisy_przed, "f"),
                        "odpisy_przed_programem_do": odpisy_przed_do,
                        "odpisy_przed_programem_zaliczone": None if zaliczone is None else format(zaliczone, "f"),
                    },
                    kontekst=kon.kontekst(f"strona: przyjęcie środka trwałego {nazwa}"),
                )
            except KolejkaError as blad:
                status = 409 if blad.kod == "kolejka.konflikt_tokenu" else 400
                return _strona(
                    request, kon, None,
                    wynik={"rodzaj": "blad", "tytul": "Przyjęcie środka trwałego", "tekst": str(blad), "powtorka": ""},
                    status=status,
                )
            opis = {
                "rodzaj": "ok",
                "tytul": "Przyjęcie środka trwałego zlecone",
                "tekst": (
                    f"Przyjęcie „{nazwa}” czeka w kolejce jako zadanie {zadanie.id}. Limit z kursu euro "
                    "liczy się w tle; środek pojawi się w ewidencji po wykonaniu zadania."
                ),
                "powtorka": "",
            }
            return _strona(request, kon, None, wynik=opis, status=202, zadanie=widok_zadania(zadanie))

    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            nowy = polecenia.przyjmij_srodek_trwaly(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: przyjęcie środka trwałego {nazwa}"),
                nazwa=nazwa,
                kst=kst,
                data_przyjecia=data,
                wartosc_poczatkowa=wartosc,
                rodzaj_stawki=rodzaj,
                stawka_amortyzacji_roczna=ulamek,
                faktura_zakupu_id=faktura_id,
                metoda=metoda,
                kategoria_samochodu=kategoria_samochodu or None,
                uzywany=bool(uzywany),
                uprawnienie_jednorazowe=bool(potwierdzam_uprawnienie_jednorazowe),
                potwierdzam_niemieszkalny=bool(potwierdzam_niemieszkalny),
                potwierdzam_placowke=bool(potwierdzam_placowke),
                odpisy_przed_programem=odpisy_przed,
                odpisy_przed_programem_do=odpisy_przed_do,
                odpisy_przed_programem_zaliczone=zaliczone,
                rodzaj_skladnika=rodzaj_skladnika_wybor,
                rodzaj_wnip=rodzaj_wnip_wybor,
            )
            return {"tekst": f"Przyjęto do ewidencji: „{nazwa}”, numer {nowy}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_przyjmij",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Przyjęcie środka trwałego")
        return _strona(request, kon, None, wynik=opis, status=kod)


@router.post("/srodki-trwale/nie-srodek")
def nie_srodek(
    request: Request,
    token_operacji: str = Form(""),
    faktura_zakupu: str = Form(""),
    uzasadnienie: str = Form(""),
) -> Response:
    faktura_id = _id(faktura_zakupu)
    if faktura_id is None:
        raise HTTPException(status_code=400, detail="Wybierz zakup.")
    if not uzasadnienie.strip():
        raise HTTPException(status_code=400, detail="Podaj uzasadnienie, dlaczego to nie jest środek trwały.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.oznacz_zakup_jako_nie_srodek(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: zakup nie jest środkiem, faktura {faktura_id}"),
                faktura_zakupu_id=faktura_id,
                uzasadnienie=uzasadnienie,
            )
            return {"tekst": "Zakup oznaczony jako towar. Pozycja skrzynki zamknięta; koszt w KPiR bez zmian."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_nie_srodek",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Zakup oznaczony jako towar")
        return _strona(request, kon, None, wynik=opis, status=kod)


@router.post("/srodki-trwale/samochod")
def ustaw_dane_samochodu(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    naped: str = Form(""),
    emisja_co2: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            zdanie = polecenia.ustaw_dane_samochodu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: dane samochodu środka {srodek}"),
                srodek_trwaly_id=srodek,
                emisja_co2_tekst=emisja_co2,
                naped=naped,
            )
            tekst = f"Zapisano napęd {naped} i emisję CO2 samochodu."
            return {"tekst": tekst if zdanie is None else f"{tekst} {zdanie}"}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_samochod",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Dane samochodu")
        return _strona(request, kon, srodek, wynik=opis, status=kod)


@router.post("/srodki-trwale/naprawa-limitu")
def zatwierdz_naprawe_limitu(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    kod: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            if not prowadzi_ksiegi_handlowe(kon.cfg):
                raise NieprawidloweDaneError(
                    "Naprawa limitu odpisów samochodu dotyczy ksiąg handlowych spółki. W KPiR odpis nie ma dekretu, "
                    "więc nie ma czego naprawiać.",
                    kod="ksiegi.naprawa_tor_kpir",
                )
            zapis = polecenia.zatwierdz_naprawe_limitu_samochodu(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: naprawa limitu samochodu środka {srodek}"),
                srodek_trwaly_id=srodek,
                kod=kod,
            )
            return {"tekst": zapis.tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_naprawa_limitu",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, status_odpowiedzi = widok_wyniku(wynik, stan, "Naprawa limitu samochodu")
        # Po odmowie ze starym kodem karta pokazuje świeży podgląd, bo `_strona` liczy go od nowa.
        return _strona(request, kon, srodek, wynik=opis, status=status_odpowiedzi)


@router.post("/srodki-trwale/odpis")
def zaksieguj_odpis(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    miesiac: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    okres = okres_z_napisu(miesiac)
    sprawdz_potwierdzenie(potwierdzenie, f"ODPIS {okres}")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zaksieguj_odpis(
                kon.cfg,
                kon.conn,
                srodek,
                okres,
                kontekst=kon.kontekst(f"strona: odpis amortyzacyjny środka {srodek} za {okres}"),
            )
            tekst = f"Zaksięgowano odpis za {okres}. {_slad_odpisu(wynik)}"
            # Wynik toru KPiR nie ma nkup z limitu, więc nie niesie pola `ostrzezenie` (tylko wynik ksiąg je ma).
            ostrzezenie = getattr(wynik, "ostrzezenie", None)
            if ostrzezenie:
                tekst += f" OSTRZEŻENIE: {ostrzezenie}"
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_odpis",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Odpis amortyzacyjny {okres}")
        return _strona(request, kon, srodek, wynik=opis, status=kod)


@router.post("/srodki-trwale/odpis-storno")
def stornuj_odpis(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    miesiac: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    okres = okres_z_napisu(miesiac)
    sprawdz_potwierdzenie(potwierdzenie, f"STORNO {okres}")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.stornuj_odpis(
                kon.cfg,
                kon.conn,
                srodek,
                okres,
                kontekst=kon.kontekst(f"strona: storno odpisu środka {srodek} za {okres}"),
            )
            return {"tekst": f"Stornowano odpis za {okres}: wpis KPiR id={wynik.kpir_wpis_id}, odpis zszedł z planu."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_odpis_storno",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, f"Storno odpisu {okres}")
        return _strona(request, kon, srodek, wynik=opis, status=kod)


@router.post("/srodki-trwale/stawka-roku")
def zmien_stawke_roku(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    rok: str = Form(""),
    stawka: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    if len(rok.strip()) != 4 or not rok.strip().isdigit():
        raise HTTPException(status_code=400, detail="Rok podaj czterema cyframami, np. 2027.")
    try:
        stawka_ulamek = parsuj_procent(stawka)
    except NieprawidloweDaneError as blad:
        raise HTTPException(status_code=400, detail=str(blad)) from blad
    rok_liczba = int(rok)
    przypadek = podstawa.strip() or None
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            polecenia.zmien_stawke_roku(
                kon.cfg,
                kon.conn,
                srodek,
                rok_liczba,
                stawka_ulamek,
                podstawa=przypadek,
                kontekst=kon.kontekst(f"strona: stawka na rok {rok_liczba}, składnik {srodek}"),
            )
            return {"tekst": f"Stawka za {rok_liczba} rok zapisana dla składnika {srodek}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_stawka_roku",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Stawka na rok")
        return _strona(request, kon, srodek, wynik=opis, status=kod)


@router.post("/srodki-trwale/zbycie")
def zbadz_skladnik(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    data_zbycia: str = Form(""),
    przyczyna: str = Form(""),
    dokument: str = Form(""),
    przychod: str = Form(""),
    wpis_kpir: str = Form(""),
    powod_innego: str = Form(""),
    ubezpieczony_dobrowolnie: str = Form(""),
    potwierdzenie: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    sprawdz_potwierdzenie(potwierdzenie, f"ZBYCIE SKLADNIKA {srodek}")
    if przyczyna not in PRZYCZYNY_ZBYCIA:
        raise HTTPException(status_code=400, detail="Wybierz przyczynę zbycia z listy.")
    if not dokument.strip():
        raise HTTPException(status_code=400, detail="Podaj dokument zbycia.")
    if ubezpieczony_dobrowolnie not in ("", "tak", "nie"):
        raise HTTPException(status_code=400, detail="Odpowiedź o ubezpieczeniu: tak, nie albo nie dotyczy.")
    ubezpieczony = None if not ubezpieczony_dobrowolnie else ubezpieczony_dobrowolnie == "tak"
    data = _data(data_zbycia, "Data zbycia")
    kwota_przychodu = _kwota(przychod, "Przychód ze zbycia")
    wpis_faktury = _id(wpis_kpir)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            wynik = polecenia.zbadz_skladnik(
                kon.cfg,
                kon.conn,
                srodek,
                kontekst=kon.kontekst(f"strona: zbycie składnika majątku {srodek}"),
                data_zbycia=data,
                przyczyna=przyczyna,
                dokument=dokument.strip(),
                przychod=kwota_przychodu,
                przychod_z_kpir_wpisu_id=wpis_faktury,
                powod_innego=powod_innego or None,
                ubezpieczony_dobrowolnie=ubezpieczony,
            )
            return {
                "tekst": f"{opis_zapisu_zbycia(wynik.zbycie)} "
                f"Eksporty: {', '.join(p.name for p in wynik.eksport)}."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_zbycie",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Zbycie składnika")
        return _strona(request, kon, srodek, wynik=opis, status=kod)


@router.post("/srodki-trwale/jpk-st-dane")
def uzupelnij_dane_jpk_st(
    request: Request,
    token_operacji: str = Form(""),
    id: str = Form(""),  # noqa: A002 — nazwa pola formularza
    rodzaj: str = Form(""),
    sposob: str = Form(""),
    data_nabycia: str = Form(""),
    dokument_przyjecia: str = Form(""),
    wydatki_nabycia: str = Form(""),
    kategoria_samochodu: str = Form(""),
    potwierdzam_placowke: str = Form(""),
    odpisy_przed_programem: str = Form(""),
    odpisy_przed_programem_do: str = Form(""),
    odpisy_przed_programem_zaliczone: str = Form(""),
) -> Response:
    srodek = _id(id)
    if srodek is None:
        raise HTTPException(status_code=400, detail="Wskaż środek trwały.")
    rodzaj_skladnika = rodzaj.strip() or None
    sposob_nabycia = sposob.strip() or None
    if rodzaj_skladnika is not None and rodzaj_skladnika not in RODZAJE_SKLADNIKA:
        raise HTTPException(status_code=400, detail="Wybierz rodzaj składnika z listy.")
    if sposob_nabycia is not None and sposob_nabycia not in SPOSOBY_NABYCIA:
        raise HTTPException(status_code=400, detail="Wybierz sposób nabycia z listy.")
    kategoria = kategoria_samochodu.strip() or None
    if kategoria is not None and kategoria not in (*KATEGORIE_SAMOCHODU, SAMOCHOD_NIEOSOBOWY):
        raise HTTPException(status_code=400, detail="Wybierz kategorię samochodu z listy.")
    data = _data(data_nabycia, "Data nabycia") if data_nabycia.strip() else None
    dokument = dokument_przyjecia.strip() or None
    wydatki = _kwota(wydatki_nabycia, "Wydatki na nabycie") if wydatki_nabycia.strip() else None
    placowka = bool(potwierdzam_placowke)
    odpisy_przed = _kwota(odpisy_przed_programem, "Odpisy sprzed programu") if odpisy_przed_programem.strip() else None
    odpisy_przed_do = odpisy_przed_programem_do.strip() or None
    zaliczone = _kwota(odpisy_przed_programem_zaliczone, "Zaliczone do kosztów") if odpisy_przed_programem_zaliczone.strip() else None
    if (
        rodzaj_skladnika is None
        and sposob_nabycia is None
        and data is None
        and dokument is None
        and wydatki is None
        and kategoria is None
        and not placowka
        and odpisy_przed is None
        and odpisy_przed_do is None
        and zaliczone is None
    ):
        raise HTTPException(status_code=400, detail="Wypełnij choć jedno pole do uzupełnienia.")
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            pliki, rada = polecenia.uzupelnij_dane_jpk_st(
                kon.cfg,
                kon.conn,
                srodek,
                kon.rok_biezacy,
                kontekst=kon.kontekst(f"strona: metadane JPK_ST środka {srodek}"),
                rodzaj_skladnika=rodzaj_skladnika,
                data_nabycia=data,
                sposob_nabycia=sposob_nabycia,
                dokument_przyjecia=dokument,
                wydatki_nabycia=wydatki,
                kategoria_samochodu=kategoria,
                potwierdzam_placowke=placowka,
                odpisy_przed_programem=odpisy_przed,
                odpisy_przed_programem_do=odpisy_przed_do,
                odpisy_przed_programem_zaliczone=zaliczone,
            )
            tekst = f"Metadane JPK_ST uzupełnione. Eksporty: {', '.join(p.name for p in pliki)}."
            if rada:
                tekst += " " + rada
            return {"tekst": tekst}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "srodek_jpk_st",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, kod = widok_wyniku(wynik, stan, "Metadane JPK_ST")
        return _strona(request, kon, srodek, wynik=opis, status=kod)


@router.post("/srodki-trwale/wyposazenie")
def dodaj_wyposazenie(
    request: Request,
    token_operacji: str = Form(""),
    nazwa: str = Form(""),
    data_nabycia: str = Form(""),
    data_przyjecia: str = Form(""),
    dowod: str = Form(""),
    cena: str = Form(""),
    uwagi: str = Form(""),
) -> Response:
    """Pozycja ewidencji wyposazenia: ta sama usluga co `wyposazenie dodaj` i okno. Zadne pole nie
    ma wartosci domyslnej; odmowe z nazwa pola daje usluga, a odmowa zwalnia token."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            pozycja = polecenia.dodaj_wyposazenie(
                kon.cfg,
                kon.conn,
                kontekst=kon.kontekst(f"strona: wyposażenie {nazwa.strip()}"),
                data_nabycia=data_nabycia.strip() or None,
                data_przyjecia=data_przyjecia.strip() or None,
                numer_dowodu_zakupu=dowod.strip() or None,
                nazwa=nazwa.strip() or None,
                cena_nabycia=cena.strip() or None,
                uwagi=uwagi.strip() or None,
            )
            return {"tekst": f"Zapisano wyposażenie nr {pozycja.id}: {pozycja.nazwa}."}

        wynik, stan_operacji = operacje.jednorazowo(
            kon.ust,
            "wyposazenie_dodaj",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        opis, _ = widok_wyniku(wynik, stan_operacji, "Wyposażenie")
        return _strona(request, kon, None, wynik=opis, status=200 if "tekst" in wynik else 400)
