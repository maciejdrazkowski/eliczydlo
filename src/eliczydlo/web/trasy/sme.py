"""Zwolnienie SME (art. 113b ustawy o VAT) na stronie — odpowiednik `gui/screens/sme.py`.

Odczyt: `polecenia.pobierz_zwolnienie_sme` i `polecenia.pobierz_stan_sme` (te same funkcje co CLI
`sme pokaz` i okno). Zapisy: numer EX z państwami i kurs EBC roku, każdy jako operacja z jednorazowym
tokenem (`uruchom`), a odmowa usługi wraca komunikatem. Informacja kwartalna wraca jako plik do pobrania
(`odpowiedz_wyniku_pliku`), ta sama treść co w katalogu eksportu. Strona układa napisy z formularza,
a kwoty formatuje `formaty`; nie liczy.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import sme as uslugi_sme
from eliczydlo.web import formaty, operacje
from eliczydlo.web.akcje import Wynik, uruchom, uzupelnij, wybor_z
from eliczydlo.web.ekrany import (
    Ekran,
    KontekstEkranu,
    lata_do_wyboru,
    otworz,
    rok_domyslny_ekranu,
    rok_z_napisu,
    strona_ekranu,
)
from eliczydlo.web.pobieranie import dozwolone_korzenie, odpowiedz_wyniku_pliku

router = APIRouter()
EKRAN = Ekran(klucz="sme", sciezka="/sme")

KWARTALY = (("1", "I kwartał"), ("2", "II kwartał"), ("3", "III kwartał"), ("4", "IV kwartał"))


def _data(dzien: date) -> str:
    return f"{dzien:%d.%m.%Y}"


def _opis_panstwa(panstwo: uslugi_sme.PanstwoZwolnienia) -> str:
    """Państwo ze zwolnieniem: do kiedy trwa (włącznie) albo że bez końca, tak jak `sme pokaz` w CLI."""
    if panstwo.do is None:
        return f"{panstwo.kod}: zwolnienie bez końca"
    return f"{panstwo.kod}: zwolnienie do {_data(panstwo.do)} włącznie"


def _komunikat_rezygnacji(zw: uslugi_sme.Zwolnienie, panstwa: str, zlozono: str) -> str:
    """Rezygnacja zapisana, a potem ostatni dzień zwolnienia każdego rezygnującego państwa i dezaktywacja numeru EX."""
    linie: list[str] = []
    if zw.numer_do is None:
        linie.append(f"Rezygnacja zapisana dla państw {panstwa.strip().upper()}, zgłoszona {zlozono.strip()}.")
    else:
        linie.append(
            f"Rezygnacja zapisana. Numer EX {zw.numer_ex} dezaktywowany, ostatni dzień ważności {_data(zw.numer_do)}."
        )
    for kod in panstwa.split(","):
        wpis = zw.panstwo(kod.strip().upper())
        if wpis is not None and wpis.do is not None:
            linie.append(f"Państwo {wpis.kod}: zwolnienie do {_data(wpis.do)} włącznie.")
    return " ".join(linie)


def _rok(tekst: str) -> int:
    uzupelnij({"rok": tekst})
    try:
        return int(tekst.strip())
    except ValueError:
        raise ValueError("Pole „rok” musi być liczbą, np. 2027.") from None


@router.get(EKRAN.sciezka)
def sme(request: Request) -> Response:
    with otworz(request, EKRAN) as kon:
        rok = rok_z_napisu(request.query_params.get("rok"), rok_domyslny_ekranu(request, kon))
        zwolnienie = polecenia.pobierz_zwolnienie_sme(
            kon.cfg, kon.conn, kontekst=kon.kontekst("zwolnienie SME")
        )
        stan = polecenia.pobierz_stan_sme(kon.cfg, kon.conn, rok=rok, kontekst=kon.kontekst("stan SME"))
        profil = None
        if zwolnienie is not None:
            profil = {
                "numer_ex": zwolnienie.numer_ex,
                "panstwa": [_opis_panstwa(p) for p in zwolnienie.okresy],
                "od": zwolnienie.od.isoformat(),
                "uprzednie": ""
                if zwolnienie.uprzednie_powiadomienie is None
                else zwolnienie.uprzednie_powiadomienie.isoformat(),
                "numer_do": "" if zwolnienie.numer_do is None else _data(zwolnienie.numer_do),
            }
    return strona_ekranu(
        request,
        kon,
        "sme.html",
        {
            "rok": str(rok),
            "lata": [(r, r) for r in lata_do_wyboru(kon.teraz.year, rok)],
            "profil": profil,
            "kurs": stan.kurs_tekst,
            "kurs_dzien": "" if stan.kurs_dzien is None else stan.kurs_dzien.isoformat(),
            "kurs_zrodlo": stan.kurs_zrodlo or "",
            "limit": formaty.euro(stan.limit),
            "brak_limitu": stan.brak_limitu or "",
            "obrot": formaty.euro(stan.obrot),
            "brak_obrotu": stan.brak_obrotu or "",
            "przekroczenie": stan.opis_przekroczenia() or "",
            "kwartaly": KWARTALY,
            "token_zwolnienie": operacje.nowy_token(),
            "token_kurs": operacje.nowy_token(),
            "token_kurs_waluty": operacje.nowy_token(),
            "token_rezygnacja": operacje.nowy_token(),
            "token_popraw_kurs_waluty": operacje.nowy_token(),
            "token_informacja": operacje.nowy_token(),
            "token_zlozenie": operacje.nowy_token(),
            "token_uprzednie": operacje.nowy_token(),
            "token_dezaktywacja": operacje.nowy_token(),
            "token_kurs_popraw": operacje.nowy_token(),
        },
    )


@router.post(f"{EKRAN.sciezka}/zwolnienie")
def zapisz_zwolnienie(
    request: Request,
    token_operacji: str = Form(""),
    numer_ex: str = Form(""),
    panstwa: str = Form(""),
    od: str = Form(""),
    uprzednie: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        # Dzień uprzedniego powiadomienia można pominąć, więc nie ma go wśród pól obowiązkowych.
        uzupelnij({"numer EX": numer_ex, "państwa": panstwa, "od": od})
        polecenia.zapisz_zwolnienie_sme(
            kon.cfg,
            kon.conn,
            numer_ex=numer_ex,
            panstwa_tekst=panstwa,
            od_tekst=od,
            uprzednie_tekst=uprzednie,
            kontekst=kon.kontekst(f"strona: zwolnienie SME {numer_ex.strip()}"),
        )
        return f"Zapisano numer EX {numer_ex.strip().upper()} dla państw {panstwa.strip().upper()} od {od.strip()}."

    # Samo potwierdzenie, bez kwoty: po zapisie strona przeładowuje się sama i dostaje nowy token, więc kolejny zapis
    # z innymi danymi idzie jako nowa operacja, a nie jako powtórka tego wyniku.
    return uruchom(
        request,
        EKRAN,
        operacja="sme_zwolnienie",
        tytul="Zapis numeru EX",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/uprzednie")
def zapisz_uprzednie(
    request: Request,
    token_operacji: str = Form(""),
    data: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"data powiadomienia": data})
        zw = polecenia.ustaw_uprzednie_powiadomienie_sme(
            kon.cfg,
            kon.conn,
            data_tekst=data,
            kontekst=kon.kontekst("strona: data uprzedniego powiadomienia SME"),
        )
        return f"Zapisano datę uprzedniego powiadomienia {zw.uprzednie_powiadomienie} dla numeru EX {zw.numer_ex}."

    return uruchom(
        request,
        EKRAN,
        operacja="sme_uprzednie",
        tytul="Data uprzedniego powiadomienia",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/dezaktywacja")
def dezaktywuj_numer(
    request: Request,
    token_operacji: str = Form(""),
    dzien: str = Form(""),
    podstawa: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"dzień postanowienia": dzien, "podstawa": podstawa})
        zw = polecenia.dezaktywuj_numer_ex_sme(
            kon.cfg,
            kon.conn,
            dzien_tekst=dzien,
            podstawa=podstawa,
            kontekst=kon.kontekst("strona: dezaktywacja numeru EX SME"),
        )
        return (
            f"Numer EX {zw.numer_ex} dezaktywowany: ostatni dzień ważności {zw.numer_do} "
            f"(postanowienie z {dzien.strip()}, {podstawa.strip()})."
        )

    return uruchom(
        request,
        EKRAN,
        operacja="sme_dezaktywacja",
        tytul="Dezaktywacja numeru EX",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odswiez_sam=True,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/kurs")
def zapisz_kurs(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    dzien_kursu: str = Form(""),
    kurs: str = Form(""),
    zrodlo: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        rok_liczba = _rok(rok)
        uzupelnij({"dzień kursu": dzien_kursu, "kurs": kurs, "źródło": zrodlo})
        polecenia.zapisz_kurs_euro_sme(
            kon.cfg,
            kon.conn,
            rok=rok_liczba,
            dzien_kursu_tekst=dzien_kursu,
            kurs_tekst=kurs,
            zrodlo=zrodlo,
            kontekst=kon.kontekst(f"strona: kurs euro EBC na rok {rok_liczba}"),
        )
        return f"Zapisano kurs euro EBC {kurs.strip()} na rok {rok_liczba} (dzień kursu {dzien_kursu.strip()})."

    return uruchom(
        request,
        EKRAN,
        operacja="sme_kurs",
        tytul="Zapis kursu euro EBC",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/rezygnacja")
def rezygnuj_zwolnienie(
    request: Request,
    token_operacji: str = Form(""),
    panstwa: str = Form(""),
    zlozono: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        uzupelnij({"państwa": panstwa, "zgłoszono": zlozono})
        zw = polecenia.rezygnuj_zwolnienie_sme(
            kon.cfg,
            kon.conn,
            panstwa_tekst=panstwa,
            zlozono_tekst=zlozono,
            kontekst=kon.kontekst(f"strona: rezygnacja SME {panstwa.strip().upper()}"),
        )
        return _komunikat_rezygnacji(zw, panstwa, zlozono)

    return uruchom(
        request,
        EKRAN,
        operacja="sme_rezygnacja",
        tytul="Rezygnacja ze zwolnienia SME",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/kurs-waluty-popraw")
def popraw_kurs_waluty(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    waluta: str = Form(""),
    dzien_kursu: str = Form(""),
    kurs: str = Form(""),
    zrodlo: str = Form(""),
    powod: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        rok_liczba = _rok(rok)
        uzupelnij({"waluta": waluta, "dzień kursu": dzien_kursu, "kurs": kurs, "źródło": zrodlo, "powód": powod})
        kod = waluta.strip().upper()
        nieaktualne = polecenia.popraw_kurs_waluty_sme(
            kon.cfg,
            kon.conn,
            rok=rok_liczba,
            waluta=kod,
            dzien_kursu_tekst=dzien_kursu,
            kurs_tekst=kurs,
            zrodlo=zrodlo,
            powod=powod,
            kontekst=kon.kontekst(f"strona: korekta kursu EBC {kod} na rok {rok_liczba}"),
        )
        dopisek = (
            "" if not nieaktualne
            else " Sprawdź faktury, które mogły dostać numer ze zwolnieniem przy starym kursie: "
            + ", ".join(nieaktualne) + "."
        )
        return f"Skorygowano kurs EBC {kod} na rok {rok_liczba}: {kurs.strip()} (dzień kursu {dzien_kursu.strip()})." + dopisek

    return uruchom(
        request,
        EKRAN,
        operacja="sme_kurs_waluty_popraw",
        tytul="Korekta kursu EBC waluty",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/kurs-popraw")
def popraw_kurs(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    dzien_kursu: str = Form(""),
    kurs: str = Form(""),
    zrodlo: str = Form(""),
    powod: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> Wynik:
        rok_liczba = _rok(rok)
        uzupelnij({"dzień kursu": dzien_kursu, "kurs": kurs, "źródło": zrodlo, "powód": powod})
        nieaktualne = polecenia.popraw_kurs_euro_sme(
            kon.cfg,
            kon.conn,
            rok=rok_liczba,
            dzien_kursu_tekst=dzien_kursu,
            kurs_tekst=kurs,
            zrodlo=zrodlo,
            powod=powod,
            kontekst=kon.kontekst(f"strona: korekta kursu euro EBC na rok {rok_liczba}"),
        )
        linie = [f"Skorygowano kurs euro EBC na rok {rok_liczba}: {kurs.strip()} (dzień kursu {dzien_kursu.strip()})."]
        if nieaktualne:
            linie.append(
                "Uwaga: obrót roku liczy się już nowym kursem. Sprawdź sprzedaże w złotych, które mogły dostać "
                "numer ze zwolnieniem przy starym kursie: " + ", ".join(nieaktualne) + "."
            )
        # Ostrzeżenie w wyniku zostawia odsyłacz do przeładowania zamiast samego przeładowania, żeby nie zgubić listy.
        return Wynik(linie=tuple(linie), ostrzezenia=bool(nieaktualne))

    return uruchom(
        request,
        EKRAN,
        operacja="sme_kurs_popraw",
        tytul="Korekta kursu euro EBC",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
        ustawia_stan=True,
    )


@router.post(f"{EKRAN.sciezka}/kurs-waluty")
def zapisz_kurs_waluty(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    waluta: str = Form(""),
    dzien_kursu: str = Form(""),
    kurs: str = Form(""),
    zrodlo: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        rok_liczba = _rok(rok)
        uzupelnij({"waluta": waluta, "dzień kursu": dzien_kursu, "kurs": kurs, "źródło": zrodlo})
        kod = waluta.strip().upper()
        polecenia.zapisz_kurs_waluty_sme(
            kon.cfg,
            kon.conn,
            rok=rok_liczba,
            waluta=kod,
            dzien_kursu_tekst=dzien_kursu,
            kurs_tekst=kurs,
            zrodlo=zrodlo,
            kontekst=kon.kontekst(f"strona: kurs EBC {kod} na rok {rok_liczba}"),
        )
        return f"Zapisano kurs EBC {kod} {kurs.strip()} na rok {rok_liczba} (dzień kursu {dzien_kursu.strip()})."


    return uruchom(
        request,
        EKRAN,
        operacja="sme_kurs_waluty",
        tytul="Zapis kursu EBC waluty",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/zlozenie")
def zapisz_zlozenie(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    kwartal: str = Form(""),
    data: str = Form(""),
) -> Response:
    def wykonaj(kon: KontekstEkranu) -> str:
        rok_liczba = _rok(rok)
        kwartal_wybrany = int(wybor_z(kwartal, (k for k, _ in KWARTALY), "kwartał"))
        uzupelnij({"data złożenia": data})
        polecenia.zapisz_zlozenie_informacji_sme(
            kon.cfg,
            kon.conn,
            rok=rok_liczba,
            kwartal=kwartal_wybrany,
            data_tekst=data,
            kontekst=kon.kontekst(f"strona: złożenie informacji SME {rok_liczba} kw{kwartal_wybrany}"),
        )
        return (
            f"Odnotowano złożenie informacji za {kwartal_wybrany}. kwartał {rok_liczba} r. z dnia {data.strip()}."
        )


    return uruchom(
        request,
        EKRAN,
        operacja="sme_zlozenie",
        tytul="Złożenie informacji kwartalnej",
        token=token_operacji,
        wykonaj=wykonaj,
        odswiez=EKRAN.sciezka,
        odmowa_zwalnia_token=True,
    )


@router.post(f"{EKRAN.sciezka}/informacja")
def informacja_kwartalna(
    request: Request,
    token_operacji: str = Form(""),
    rok: str = Form(""),
    kwartal: str = Form(""),
) -> Response:
    """Informacja kwartalna SME jako plik do pobrania: ta sama usługa co okno i `sme informacja`."""
    with otworz(request, EKRAN) as kon:

        def wykonaj() -> dict[str, Any]:
            rok_liczba = _rok(rok)
            kwartal_wybrany = int(wybor_z(kwartal, (k for k, _ in KWARTALY), "kwartał"))
            sciezka = polecenia.wydruk_informacji_sme(
                kon.cfg,
                kon.conn,
                rok=rok_liczba,
                kwartal=kwartal_wybrany,
                kontekst=kon.kontekst(f"strona: informacja kwartalna SME {rok_liczba} kw{kwartal_wybrany}"),
            )
            return {"plik": str(sciezka)}

        # Klucz niesie rok i kwartał: pobranie innego kwartału tym samym tokenem oddaje jego plik, a nie zapisany
        # wynik poprzedniego. Surowe pola wystarczą: błędny rok albo kwartał kończy się odmową w `wykonaj`.
        operacja = f"sme_informacja:{rok.strip()}:{kwartal.strip()}"
        # Odmowy (rok, kwartał, brak danych do informacji) padają przed zapisem pliku, a plik zapisuje się jako
        # ostatni krok. Zwolnienie oddaje więc token poprawionemu wysłaniu, zamiast zwracać starą odmowę.
        wynik, stan = operacje.jednorazowo(
            kon.ust,
            operacja,
            token_operacji,
            wykonaj,
            skrot_danych=request.state.skrot_danych,
            odmowa_zwalnia_token=True,
        )
        return odpowiedz_wyniku_pliku(request, wynik, stan, "Informacja kwartalna SME", dozwolone_korzenie(kon.cfg))
