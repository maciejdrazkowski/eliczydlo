"""Ekran „Ryczałt" na stronie: ewidencja przychodów ryczałtowca (art. 12 ust. 1
ustawy o zryczałtowanym podatku dochodowym), dopisanie przychodu, korekta wpisu
i JPK_EWP(4) za okres.

Ta sama droga usługowa (`uslugi.ryczalt`) co CLI `ryczalt` i okno. Wszystkie POST-y
idą przez `operacje.jednorazowo` (token operacji), więc powtórne wysłanie tego
samego formularza nie dopisuje drugi raz ani nie zapisuje drugiego pliku.
Odmowa programu (punkt poza wersją, brak wpisów w okresie, korekta ponad wpis)
wraca jako treść strony, nie jako 500.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, Request, Response

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.klienci import polecenia
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.web import ekrany, formaty, operacje
from eliczydlo.web.ekrany import otworz
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_plikiem

router = APIRouter()
EKRAN = ekrany.Ekran(klucz="ryczalt", sciezka="/ryczalt")

_KOLUMNY = [
    ekrany.Kolumna("nr", "Nr"),
    ekrany.Kolumna("data", "Data uzyskania"),
    ekrany.Kolumna("wpis", "Wpisano"),
    ekrany.Kolumna("punkt", "Punkt"),
    ekrany.Kolumna("najem", "Najem (art. 6 ust. 1a)"),
    ekrany.Kolumna("stawka", "Stawka"),
    ekrany.Kolumna("kwota", "Kwota", liczba=True),
    ekrany.Kolumna("dowod", "Numer dowodu"),
    ekrany.Kolumna("korekta", "Korekta wpisu"),
]


def _wiersz(w: Any) -> dict[str, str]:
    return {
        "nr": str(w.id),
        "data": w.data_uzyskania.isoformat(),
        "wpis": w.data_wpisu.isoformat(),
        "punkt": w.punkt,
        "najem": uslugi_ryczalt.etykieta_najmu(w),
        "stawka": f"{w.stawka_procent} %",
        "kwota": formaty.kwota(w.kwota),
        "dowod": w.numer_dowodu,
        "korekta": "" if w.korygowany_id is None else f"nr {w.korygowany_id}",
    }


def _data(tekst: str) -> date:
    try:
        return date.fromisoformat(tekst)
    except ValueError:
        raise NieprawidloweDaneError(
            "Data musi mieć postać RRRR-MM-DD.", kod="ryczalt.data_niepoprawna"
        ) from None


def _data_opcjonalna(tekst: str) -> date | None:
    """Pusta data wpisu znaczy „dziś” (adapter to ustala); zła data jest odmową."""
    return None if not tekst.strip() else _data(tekst.strip())


def _nr_wpisu(tekst: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            "Nr wpisu musi być liczbą całkowitą z kolumny „Nr” w ewidencji.",
            kod="ryczalt.nr_wpisu_niepoprawny",
        ) from None


def _widok_wyniku(wynik: dict[str, Any], stan: str) -> dict[str, Any]:
    return {
        "tekst": str(wynik.get("tekst", wynik.get("blad", ""))),
        "blad": "blad" in wynik,
        "powtorka": stan == "powtorka",
    }


def _strona(
    request: Request,
    kon: Any,
    *,
    wynik_przychodu: dict[str, Any] | None = None,
    wynik_korekty: dict[str, Any] | None = None,
    wynik_najem: dict[str, Any] | None = None,
    wynik_kontrahenta: dict[str, Any] | None = None,
    wynik_jpk: dict[str, Any] | None = None,
    wynik_zaliczki: dict[str, Any] | None = None,
    wynik_zdrowotnej: dict[str, Any] | None = None,
    wynik_rocznej: dict[str, Any] | None = None,
    wynik_kwartalnej: dict[str, Any] | None = None,
    wynik_pit28: dict[str, Any] | None = None,
    wynik_pit28_xml: dict[str, Any] | None = None,
    wynik_przychod_roku: dict[str, Any] | None = None,
    status: int = 200,
) -> Response:
    # Bez `?rok=` strona pokazuje rok miesiąca z nagłówka (`kon.rok_okresu`) na każdej metodzie, także po zapisie.
    # `?rok=RRRR` wybiera inny.
    surowy_rok = (request.query_params.get("rok") or "").strip()
    rok = ekrany.rok_z_napisu(surowy_rok, kon.rok_okresu) if surowy_rok else kon.rok_okresu
    ewidencja = polecenia.pobierz_ewidencje_ryczalt(
        kon.cfg, kon.conn, rok, kontekst=kon.kontekst("strona: ewidencja ryczałtu")
    )
    lata = sorted({int(r) for r in ekrany.lata_do_wyboru(kon.rok_biezacy, rok)}, reverse=True)
    kontekst: dict[str, Any] = {
        "rok_napis": str(rok),
        "zakladki_lat": [
            # Miesiąc z nagłówka zostaje, rok z zakładki wygrywa (jak na zamknięciach): nagłówek i ekran pokazują ten sam rok.
            {"etykieta": str(r), "adres": f"{EKRAN.sciezka}?rok={r}&okres={r}-{kon.okres[5:7]}", "aktywna": r == rok}
            for r in lata
        ],
        "kolumny": _KOLUMNY,
        "wiersze": [_wiersz(w) for w in ewidencja.wiersze],
        "liczba": str(len(ewidencja.wiersze)),
        "suma": formaty.kwota(ewidencja.suma),
        "punkty": [{"wartosc": p, "etykieta": e} for p, e in uslugi_ryczalt.punkty_do_wyboru()],
        "token_przychod": operacje.nowy_token(),
        "token_korekta": operacje.nowy_token(),
        "token_najem": operacje.nowy_token(),
        "token_kontrahent": operacje.nowy_token(),
        "token_jpk": operacje.nowy_token(),
        "token_zaliczka": operacje.nowy_token(),
        "token_zdrowotna": operacje.nowy_token(),
        "token_roczna": operacje.nowy_token(),
        "token_kwartalna": operacje.nowy_token(),
        "token_pit28": operacje.nowy_token(),
        "token_pit28_xml": operacje.nowy_token(),
        "token_pit28_xml_plik": operacje.nowy_token(),
        "token_przychod_roku": operacje.nowy_token(),
        "pkt_4_powiazany_stawka": rejestr_regul.procent_tekst(
            rejestr_regul.RYCZALT_STAWKA_PKT_4_POWIAZANY, rejestr_regul.poczatek(rejestr_regul.RYCZALT_STAWKA_PKT_4_POWIAZANY)
        ),
        "pkt_4_powiazany_od": f"{rejestr_regul.poczatek(rejestr_regul.RYCZALT_STAWKA_PKT_4_POWIAZANY):%d.%m.%Y}",
        "udzial_odliczenia_zdrowotnej": rejestr_regul.procent_tekst(
            rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, kon.teraz.date()
        ),
    }
    if wynik_przychodu is not None:
        kontekst["wynik_przychodu"] = wynik_przychodu
    if wynik_korekty is not None:
        kontekst["wynik_korekty"] = wynik_korekty
    if wynik_najem is not None:
        kontekst["wynik_najem"] = wynik_najem
    if wynik_kontrahenta is not None:
        kontekst["wynik_kontrahenta"] = wynik_kontrahenta
    if wynik_jpk is not None:
        kontekst["wynik_jpk"] = wynik_jpk
    if wynik_zaliczki is not None:
        kontekst["wynik_zaliczki"] = wynik_zaliczki
    if wynik_zdrowotnej is not None:
        kontekst["wynik_zdrowotnej"] = wynik_zdrowotnej
    if wynik_rocznej is not None:
        kontekst["wynik_rocznej"] = wynik_rocznej
    if wynik_kwartalnej is not None:
        kontekst["wynik_kwartalnej"] = wynik_kwartalnej
    if wynik_pit28 is not None:
        kontekst["wynik_pit28"] = wynik_pit28
    if wynik_pit28_xml is not None:
        kontekst["wynik_pit28_xml"] = wynik_pit28_xml
    if wynik_przychod_roku is not None:
        kontekst["wynik_przychod_roku"] = wynik_przychod_roku
    return ekrany.strona_ekranu(request, kon, "ryczalt/ryczalt.html", kontekst, status=status)


@router.get(EKRAN.sciezka)
def ryczalt(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        return _strona(request, kon)


def _najem_z_formularza(wartosc: str) -> bool | None:
    """`tak` albo `nie` z formularza; pusto to brak cechy, co punkt 4 odrzuci."""
    return {"tak": True, "nie": False}.get(wartosc)


@router.post("/ryczalt/przychod")
def post_przychod(
    request: Request,
    data: str = Form(""),
    kwota: str = Form(""),
    punkt: str = Form(""),
    dowod: str = Form(""),
    data_wpisu: str = Form(""),
    podmiot_powiazany: str = Form(""),
    najem_prywatny: str = Form(""),
    mimo_powtorzenia: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Dopisanie przychodu do ewidencji (ta sama usługa co CLI `ryczalt przychod dodaj`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wpis = polecenia.dodaj_przychod_ryczalt(
                kon.cfg,
                kon.conn,
                data_uzyskania=_data(data),
                kwota=kwota,
                punkt=punkt,
                numer_dowodu=dowod,
                data_wpisu=_data_opcjonalna(data_wpisu),
                podmiot_powiazany=podmiot_powiazany == "on",
                najem_prywatny=_najem_z_formularza(najem_prywatny),
                mimo_powtorzenia=mimo_powtorzenia == "on",
                kontekst=kon.kontekst("strona: przychód ryczałtu"),
            )
            return {
                "tekst": f"Zapisano przychód {formaty.kwota(wpis.kwota)} "
                f"(pkt {wpis.punkt}, stawka {wpis.stawka_procent} %)."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_przychod",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_przychodu=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/korekta")
def post_korekta(
    request: Request,
    nr: str = Form(""),
    data: str = Form(""),
    kwota: str = Form(""),
    dowod: str = Form(""),
    data_wpisu: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Korekta wpisu: osobny wiersz z kwotą ujemną (ta sama usługa co CLI `ryczalt przychod skoryguj`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            korekty = polecenia.skoryguj_przychod_ryczalt(
                kon.cfg,
                kon.conn,
                id_wpisu=_nr_wpisu(nr),
                kwota=kwota,
                numer_dowodu=dowod,
                data_uzyskania=_data(data),
                data_wpisu=_data_opcjonalna(data_wpisu),
                kontekst=kon.kontekst("strona: korekta wpisu ryczałtu"),
            )
            return {"tekst": uslugi_ryczalt.tekst_korekty(korekty)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_korekta",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_korekty=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/przychod-roku")
def post_przychod_roku(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Potwierdzenie kompletności ewidencji roku (ta sama usługa co CLI `ryczalt przychod-roku potwierdz`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            try:
                rok_liczba = int(rok.strip())
            except ValueError:
                raise NieprawidloweDaneError("Podaj rok w postaci RRRR.", kod="ryczalt.rok_zly") from None
            polecenia.potwierdz_przychod_roku_ryczalt(
                kon.cfg,
                kon.conn,
                rok=rok_liczba,
                kontekst=kon.kontekst("strona: potwierdzenie kompletności ewidencji ryczałtu"),
            )
            return {"tekst": f"Potwierdzono kompletność ewidencji ryczałtu za {rok_liczba} r."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_przychod_roku",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_przychod_roku=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/najem")
def post_najem(
    request: Request,
    nr: str = Form(""),
    najem_prywatny: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Cecha najmu wpisu punktu 4 sprzed migracji 0252 (ta sama usługa co CLI `ryczalt przychod najem-ustaw`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            najem = _najem_z_formularza(najem_prywatny)
            if najem is None:
                raise NieprawidloweDaneError(
                    "Wybierz, czy to najem prywatny, czy działalność.", kod="ryczalt.najem_brak_cechy"
                )
            wpis = polecenia.ustaw_najem_prywatny_ryczalt(
                kon.cfg,
                kon.conn,
                id_wpisu=_nr_wpisu(nr),
                najem_prywatny=najem,
                kontekst=kon.kontekst("strona: cecha najmu wpisu ryczałtu"),
            )
            return {
                "tekst": f"Ustalono cechę najmu wpisu nr {wpis.id}: {uslugi_ryczalt.etykieta_najmu(wpis)}."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_najem",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_najem=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/kontrahent")
def post_kontrahent(
    request: Request,
    nr: str = Form(""),
    nr_ksef: str = Form(""),
    kraj: str = Form(""),
    identyfikator: str = Form(""),
    bez_kontrahenta: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Dane kontrahenta wpisu ewidencji, kolumny 5-7 JPK_EWP (ta sama usługa co CLI `ryczalt przychod kontrahent`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wpis = polecenia.ustaw_dane_kontrahenta_ryczalt(
                kon.cfg,
                kon.conn,
                id_wpisu=_nr_wpisu(nr),
                nr_ksef=nr_ksef,
                kraj=kraj,
                identyfikator=identyfikator,
                bez_kontrahenta=bez_kontrahenta == "tak",
                kontekst=kon.kontekst("strona: dane kontrahenta wpisu ryczałtu"),
            )
            opis = (
                "dowód bez kontrahenta"
                if wpis.bez_kontrahenta
                else f"kontrahent {wpis.kontrahent_kraj} {wpis.kontrahent_id}"
            )
            return {"tekst": f"Zapisano dane wpisu nr {wpis.id}: {opis}."}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_kontrahent",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_kontrahenta=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/jpk-ewp")
def post_jpk_ewp(
    request: Request,
    od: str = Form(""),
    do: str = Form(""),
    pierwsze_zlozenie: str = Form(""),
    korekta: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """JPK_EWP(4) za okres: generowanie, walidacja wobec schematu MF, zapis pliku i jego pobranie.
    Plik zapisany w dzienniku oddaje się od razu, bo kolejne wygenerowanie zmieniłoby CelZlozenia."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zapisz_jpk_ewp(
                kon.cfg,
                kon.conn,
                od=_data(od),
                do=_data(do),
                pierwsze_zlozenie=pierwsze_zlozenie == "on",
                korekta=korekta == "on",
                kontekst=kon.kontekst("strona: JPK_EWP(4)"),
            )
            return {"plik": str(wynik.sciezka)}

        # Bez `odmowa_zwalnia_token`: wpis JPK jest już zatwierdzony, a błąd zapisu pliku przychodzi po nim,
        # więc poprawione wysłanie z tym samym tokenem dopisałoby drugi wpis.
        wynik, stan = operacje.jednorazowo(
            kon.ust, "ryczalt_jpk_ewp", token_operacji, wykonaj, skrot_danych=request.state.skrot_danych
        )
        if "plik" not in wynik:
            return _strona(
                request,
                kon,
                wynik_jpk=_widok_wyniku(wynik, stan),
                status=409 if stan == "w_toku" else 200,
            )
        return odpowiedz_plikiem(Path(wynik["plik"]), korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/ryczalt/zaliczka")
def post_zaliczka(
    request: Request,
    miesiac: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Zaliczka ryczałtu za miesiąc po odliczeniu 50 % składki zdrowotnej (ta sama usługa co CLI
    `ryczalt zaliczka`). Tylko czyta ewidencję; token chroni przed ponownym wysłaniem formularza."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zaliczka_ryczalt_miesiaca(
                kon.cfg,
                kon.conn,
                miesiac=miesiac.strip(),
                kontekst=kon.kontekst("strona: zaliczka ryczałtu"),
            )
            udzial = rejestr_regul.procent_tekst(
                rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL, date.fromisoformat(f"{wynik.miesiac}-01")
            )
            return {
                "tekst": f"Za {wynik.miesiac}: przychód ewidencji {formaty.kwota(wynik.przychod)}, "
                f"odliczenie {udzial} % składki zdrowotnej {formaty.kwota(wynik.odliczenie_zdrowotnej)}, "
                f"zaliczka {formaty.kwota(wynik.zaliczka)}. {uslugi_ryczalt.TEKST_SKLADKI_SPOLECZNE_W_ZALICZCE}"
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_zaliczka",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_zaliczki=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/zaliczka-kwartalna")
def post_zaliczka_kwartalna(
    request: Request,
    rok: str = Form(""),
    kwartal: str = Form(""),
    kurs_euro: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Zaliczka ryczałtu za kwartał (ta sama usługa co CLI `ryczalt zaliczka-kwartalna`). Kurs euro
    podaje człowiek, bo sprawdzenie limitu z art. 21 ust. 1b go wymaga; web nie liczy kwot."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.zaliczka_kwartalna_ryczalt(
                kon.cfg,
                kon.conn,
                rok=_liczba(rok, "Rok"),
                kwartal=_liczba(kwartal, "Kwartał"),
                kurs_euro=kurs_euro,
                kontekst=kon.kontekst("strona: zaliczka za kwartał ryczałtu"),
            )
            return {
                "tekst": f"Za {wynik.rok} r., kwartał {wynik.kwartal}: zaliczka {formaty.kwota(wynik.zaliczka)}, "
                f"termin {wynik.termin.isoformat()}. Podstawa: {wynik.podstawa}. Tytuł przelewu: {wynik.tytul_przelewu}. "
                f"{uslugi_ryczalt.TEKST_SKLADKI_SPOLECZNE_W_ZALICZCE}"
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_zaliczka_kwartalna",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_kwartalnej=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/zdrowotna")
def post_zdrowotna(
    request: Request,
    miesiac: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Składka zdrowotna ryczałtu za miesiąc od przychodów narastająco (ta sama usługa co CLI
    `ryczalt zdrowotna`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.skladka_zdrowotna_ryczalt_miesiaca(
                kon.cfg,
                kon.conn,
                miesiac=miesiac.strip(),
                kontekst=kon.kontekst("strona: składka zdrowotna ryczałtu"),
            )
            powod = f" Powód: {wynik.powod}." if wynik.powod else ""
            return {
                "tekst": f"Składka zdrowotna za {wynik.miesiac}: {formaty.kwota(wynik.skladka)} "
                f"(przychody narastająco {formaty.kwota(wynik.przychod_narastajaco)}).{powod}"
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_zdrowotna",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_zdrowotnej=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/zdrowotna-roczna")
def post_zdrowotna_roczna(
    request: Request,
    rok: str = Form(""),
    miesiace: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Roczna składka zdrowotna ryczałtu i dopłata względem wpłat roku (ta sama usługa co CLI
    `ryczalt zdrowotna-roczna`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            rok_liczba = _liczba(rok, "Rok")
            miesiace_liczba = _liczba(miesiace, "Miesiące")
            wynik = polecenia.rozliczenie_zdrowotnej_ryczalt_roku(
                kon.cfg,
                kon.conn,
                rok=rok_liczba,
                miesiace=miesiace_liczba,
                kontekst=kon.kontekst("strona: roczna składka zdrowotna ryczałtu"),
            )
            return {
                "tekst": f"Za {wynik.rok}: przychód {formaty.kwota(wynik.przychod_roku)}, składka roczna "
                f"{formaty.kwota(wynik.skladka_roczna)}, zapłacono w roku {formaty.kwota(wynik.zaplacona)}, "
                f"dopłata {formaty.kwota(wynik.doplata)} (ujemna oznacza nadpłatę)."
            }

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_zdrowotna_roczna",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_rocznej=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/pit28-xml")
def post_pit28_xml(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Zeznanie PIT-28(28) w XML za rok: zapis do `dane/eksport` (ta sama usługa co CLI `ryczalt pit28 --xml`)
    i na stronie pozycje 232 do 238 z `tekst_zeznania_pit28`. Plik pobiera osobna trasa `/ryczalt/pit28-xml/plik`."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zeznanie = polecenia.zeznanie_pit28_ryczalt_xml(
                kon.cfg,
                kon.conn,
                rok=_liczba(rok, "Rok"),
                kontekst=kon.kontekst("strona: zeznanie PIT-28 ryczałtu"),
            )
            return {"tekst": uslugi_ryczalt.tekst_zeznania_pit28(zeznanie, miejsce=zeznanie.sciezka.name)}

        # Odmowa zwalnia token: brakujące dane (np. adres) uzupełnia się na innym ekranie i wysyła ten sam formularz.
        # Ponowne wykonanie nadpisuje jeden plik roku, więc nie ma drugiego skutku.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_pit28_xml",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_pit28_xml=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


@router.post("/ryczalt/pit28-xml/plik")
def post_pit28_xml_plik(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Plik zeznania PIT-28(28) za rok z katalogu eksportu: ten sam, który zapisuje `/ryczalt/pit28-xml`."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            zeznanie = polecenia.zeznanie_pit28_ryczalt_xml(
                kon.cfg,
                kon.conn,
                rok=_liczba(rok, "Rok"),
                kontekst=kon.kontekst("strona: plik zeznania PIT-28 ryczałtu"),
            )
            return {"plik": str(zeznanie.sciezka)}

        # Odmowa zwalnia token z tego samego powodu co w `/ryczalt/pit28-xml`.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_pit28_xml_plik",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        if "plik" not in wynik:
            return _strona(
                request,
                kon,
                wynik_pit28_xml=_widok_wyniku(wynik, stan),
                status=409 if stan == "w_toku" else 200,
            )
        return odpowiedz_plikiem(Path(wynik["plik"]), korzenie=dozwolone_korzenie(kon.cfg))


@router.post("/ryczalt/pit28")
def post_pit28(
    request: Request,
    rok: str = Form(""),
    token_operacji: str = Form(""),
) -> Response:
    """Wydruk PIT-28 za rok z ewidencji (ta sama usługa co CLI `ryczalt pit28`)."""
    operacje.sprawdz_token(token_operacji)
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, str]:
            wynik = polecenia.pit28_ryczalt_roku(
                kon.cfg,
                kon.conn,
                rok=_liczba(rok, "Rok"),
                kontekst=kon.kontekst("strona: wydruk PIT-28 ryczałtu"),
            )
            return {"tekst": uslugi_ryczalt.tekst_pit28(wynik)}

        wynik, stan = operacje.jednorazowo(
            kon.ust,
            "ryczalt_pit28",
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return _strona(
            request,
            kon,
            wynik_pit28=_widok_wyniku(wynik, stan),
            status=409 if stan == "w_toku" else 200,
        )


def _liczba(tekst: str, pole: str) -> int:
    try:
        return int(tekst.strip())
    except ValueError:
        raise NieprawidloweDaneError(
            f"{pole} musi być liczbą całkowitą.", kod="ryczalt.liczba_niepoprawna"
        ) from None
