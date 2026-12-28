"""Kodek łącza zdalnego: wyniki, argumenty i wyjątki jako odwracalny JSON.

Okno na laptopie woła na serwerze te same adaptery `klienci/polecenia.py`,
co `WatekBazy`, a wynik albo wyjątek wraca tym samym łączem (ssh, jedna
linia JSON). Ekrany sprawdzają wynik przez `isinstance` i rozpoznają
odmowy po TYPIE wyjątku (stop 9a, `BackupError`,
`httpx.TransportError`), więc kodek musi przenieść typ, nie samo zdanie.

Zasady:

- Każda wartość ma jednoznaczną postać. `None`, `bool`, `int`, `str` i
  lista to zwykły JSON; reszta to obiekt ze znacznikiem `"$t"`. Zwykły
  słownik JSON bez znacznika to niepoprawna wiadomość.
- Kwota nigdy nie jest liczbą JSON. `Decimal` idzie jako napis w zapisie
  pozycyjnym (`format(kwota, "f")`: bez wykładnika, bez zaokrąglenia, z
  zachowaniem końcowych zer), a odbiornik przyjmuje wyłącznie dokładną
  liczbę dziesiętną; `float` jest odmową po obu stronach:
  `zakoduj` go nie przyjmie, a `z_json` odrzuci każdą liczbę
  niecałkowitą i `NaN`/`Infinity`.
- Dataclassy odtwarza się wyłącznie z jawnego rejestru (`_DANE`), po
  pełnej nazwie modułu i klasy. Typ spoza rejestru to `KodekZdalnyError`
  po obu stronach łącza; kodek niczego nie importuje na podstawie nazwy
  z wiadomości.
- Wyjątek idzie jako `{typ, tresc, notatki, args, atrybuty}`. Klasa z
  rejestru (`_WYJATKI`) wraca jako TA SAMA klasa. Klasa spoza rejestru
  albo taka, której argumentów i atrybutów nie da się przesłać, wraca jako
  `OdmowaZdalnaError` z nazwą typu i treścią (jawnie, nie po cichu jako
  inna klasa).
- Wyjątki `httpx` z rodziny `RequestError` odtwarza się z samego typu i
  komunikatu: obiektu `request` nie da się przesłać, a ekrany go nie czytają.
- `Path` w wyniku to ścieżka SERWERA. Na systemie POSIX wraca jako `Path`,
  na Windows jako `PurePosixPath`: `Path` z napisem `/var/lib/...` na
  Windows zmieniłby ukośniki i skłamałby o ścieżce.
- `sqlite3.Row` idzie jako słownik i wraca jako `dict`.
- `frozenset` to wyłącznie zbiór napisów (np. kody GTU). Idzie jako lista napisów
  posortowana rosnąco bez powtórzeń; nadawca i odbiorca odrzucają każdy inny zbiór.
"""

from __future__ import annotations

from eliczydlo.bledy import KodekZdalnyError

import base64
import binascii
import functools
from fractions import Fraction
import hashlib
import importlib
import inspect
import json
import os
import re
import sqlite3
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any

import httpx

__all__ = [
    "OdmowaZdalnaError",
    "do_json",
    "klasy_danych",
    "klasy_wyjatkow",
    "nazwa_typu",
    "odkoduj",
    "odkoduj_wyjatek",
    "skrot_rejestru",
    "z_json",
    "zakoduj",
    "zakoduj_wyjatek",
]

_ZNACZNIK = "$t"

#: Kwota na drucie: opcjonalny minus, cyfry ASCII, opcjonalna część ułamkowa.
#: Bez wykładnika, plusa, spacji, `NaN` i `Infinity`.
_KWOTA = re.compile(r"-?[0-9]+(\.[0-9]+)?")


class OdmowaZdalnaError(RuntimeError):
    """Wyjątek z serwera, którego klasy okno nie zna albo nie da się
    odtworzyć. Dziedziczy po `RuntimeError`, więc `pokaz_blad_domenowy`
    pokazuje go jak każdą odmowę. `typ` to pełna nazwa klasy z serwera,
    `tresc` to `str(wyjatek)` stamtąd; zdanie dla człowieka zaczyna się od
    krótkiej nazwy typu, żeby było widać, co naprawdę odmówiło."""

    def __init__(self, typ: str, tresc: str) -> None:
        super().__init__(typ, tresc)
        self.typ = typ
        self.tresc = tresc

    def __str__(self) -> str:
        return f"{self.typ.rsplit('.', 1)[-1]}: {self.tresc}"


#: Dataclassy dopuszczone w wynikach i argumentach, jako `modul:Klasa`.
#: Lista jest jawna: nowy typ w wyniku adaptera wymaga dopisania tutaj,
#: a `test_zdalne_kodek.py` czerwieni się, gdy typ z adnotacji adaptera
#: nie jest na liście.
_DANE: tuple[str, ...] = (
    "eliczydlo.uslugi.sprzedaz_widok:SprzedazMiesiaca",
    "eliczydlo.uslugi.sprzedaz_widok:PanelFaktury",
    "eliczydlo.uslugi.sprzedaz_widok:PozycjaPanelu",
    "eliczydlo.uslugi.sprzedaz_widok:PrzebiegProby",
    "eliczydlo.uslugi.sprzedaz_widok:WpisPanelu",
    "eliczydlo.faktury.widok:WierszFaktury",
    "eliczydlo.faktury.widok:PozycjaZal15",
    "eliczydlo.uslugi.sprzedaz_widok:WierszSprzedazy",
    "eliczydlo.uslugi.sprzedaz_widok:Liczniki",
    "eliczydlo.uslugi.sprzedaz_widok:DaneZastepczej",
    "eliczydlo.bank.dopasowanie:Kandydat",
    "eliczydlo.bank.dopasowanie:Obowiazek108g",
    "eliczydlo.bank.dopasowanie:WierszDoPrzejrzenia",
    "eliczydlo.core.backup:CelBackupu",
    "eliczydlo.core.backup:WynikProbnegoOdtworzenia",
    "eliczydlo.core.podmiot:Podmiot",
    "eliczydlo.dokumenty.model:Dokument",
    "eliczydlo.faktury.kartoteka:PlanFaktury",
    "eliczydlo.faktury.kartoteka:PozycjaKartoteki",
    "eliczydlo.faktury.kartoteka:SzablonCykliczny",
    "eliczydlo.faktury.model:DaneFaktury",
    "eliczydlo.faktury.model:DaneKorekty",
    "eliczydlo.faktury.model:DaneZaliczki",
    "eliczydlo.faktury.model:KursNbp",
    "eliczydlo.faktury.model:PodgladZaliczki",
    "eliczydlo.faktury.model:Podmiot",
    "eliczydlo.faktury.model:PodmiotTrzeci",
    "eliczydlo.faktury.model:PozycjaFaktury",
    "eliczydlo.faktury.model:Sumy",
    "eliczydlo.faktury.model:ZaliczkaRozliczana",
    "eliczydlo.faktury.wezwanie:Odsetki",
    "eliczydlo.faktury.wezwanie:OkresOdsetek",
    "eliczydlo.faktury.wystaw:PodsumowaniePonowienia",
    "eliczydlo.faktury.wystaw:WynikPonowienia",
    "eliczydlo.faktury.wystaw:WynikWystawienia",
    "eliczydlo.jpk.bramka:WynikWysylkiJPK",
    "eliczydlo.jpk.dane:DaneKwartaluV7K",
    "eliczydlo.jpk.dane:DaneOkresuJPK",
    "eliczydlo.jpk.dane:WierszSprzedazy",
    "eliczydlo.jpk.dane:WierszZakupu",
    "eliczydlo.jpk.dane:ZaplataMpp",
    "eliczydlo.jpk.kr_pd:DaneKrPd",
    "eliczydlo.jpk.kr_pd:DekretKr",
    "eliczydlo.jpk.kr_pd:KontrahentKr",
    "eliczydlo.jpk.kr_pd:Podmiot",
    "eliczydlo.jpk.kr_pd:Siedziba",
    "eliczydlo.jpk.kr_pd:WierszZoisKr",
    "eliczydlo.jpk.kr_pd:ZapisKr",
    "eliczydlo.jpk.podglad:PodgladJPK",
    "eliczydlo.jpk.podglad:PodgladUPO",
    "eliczydlo.jpk.podglad:PoleDeklaracji",
    "eliczydlo.jpk.podglad:SumaK",
    "eliczydlo.jpk.podglad:SumaKontrolna",
    "eliczydlo.jpk.pkpir:DaneRokuPKPIR",
    "eliczydlo.jpk.pkpir:WierszPKPIR",
    "eliczydlo.jpk.pkpir:WynikGeneracjiPKPIR",
    "eliczydlo.jpk.st:DaneRokuST",
    "eliczydlo.jpk.st:WierszST",
    "eliczydlo.jpk.st:WynikGeneracjiST",
    "eliczydlo.jpk.v7k:WynikGeneracjiV7K",
    "eliczydlo.jpk.v7m:WynikGeneracji",
    "eliczydlo.klienci.polecenia:DaneKursuRokuCit",
    "eliczydlo.klienci.polecenia:DanePotwierdzeniaStawkiCit",
    "eliczydlo.klienci.polecenia:PodmiotRejestru",
    "eliczydlo.klienci.polecenia:WynikDomknieciaMiesiaca",
    "eliczydlo.kontrahenci.bialalista:WynikRachunku",
    "eliczydlo.kontrahenci.bialalista:WynikWeryfikacji",
    "eliczydlo.kontrahenci.cache:KontrahentCache",
    "eliczydlo.kontrahenci.gus:WynikGus",
    "eliczydlo.kontrahenci.vies:WynikVies",
    "eliczydlo.kpir.model:CiaglaoscRemanentow",
    "eliczydlo.kpir.model:PozycjaRemanentu",
    "eliczydlo.kpir.srodki_trwale:WierszWykazu",
    "eliczydlo.uslugi.sytuacje.silnik:InnyOkres",
    "eliczydlo.uslugi.sytuacje.silnik:WidokKarty",
    "eliczydlo.uslugi.sytuacje.silnik:WidokWyjscia",
    "eliczydlo.uslugi.sytuacje.silnik:WierszSytuacji",
    "eliczydlo.uslugi.sytuacje.silnik:Wykryte",
    "eliczydlo.uslugi.sytuacje.stan:DecyzjaSprawy",
    "eliczydlo.uslugi.sytuacje.warunki:WynikWarunku",
    "eliczydlo.uslugi.sytuacje.wyliczenia:WierszTabeli",
    "eliczydlo.uslugi.zakonczenie:WykazZakonczenia",
    "eliczydlo.kpir.srodki_trwale:WynikZbycia",
    "eliczydlo.kpir.reguly:PropozycjaReguly",
    "eliczydlo.kpir.reguly:RegulaZakupu",
    "eliczydlo.kpir.stan:StanKsiegi",
    "eliczydlo.kpir.stan:StanMiesiaca",
    "eliczydlo.ksef.certyfikaty:WynikWniosku",
    "eliczydlo.ksef.dosylka:WynikDosylkiFaktury",
    "eliczydlo.ksef.pull:WynikPull",
    "eliczydlo.ksef.rozstrzygnij:WynikRozstrzygniecia",
    "eliczydlo.ksef.zbiorcze:WygenerowanyIdentyfikator",
    "eliczydlo.ksef.zbiorcze:WynikZbiorczych",
    "eliczydlo.ksiegi.amortyzacja:WynikOdpisu",
    "eliczydlo.ksiegi.model:OkresObrotowy",
    "eliczydlo.ksiegi.zamkniecie:WynikZamknieciaOkresu",
    "eliczydlo.uslugi.ksiegi:PlanNaprawyLimitu",
    "eliczydlo.ksiegi.model:RecznyNkup",
    "eliczydlo.uslugi.ksiegi:WynikNaprawyLimitu",
    "eliczydlo.uslugi.ksiegi:_OdpisPonadLimit",
    "eliczydlo.ksiegi.wycena_zobowiazan:Wycena",
    "eliczydlo.ksiegi.wycena_zobowiazan:WynikWyceny",
    "eliczydlo.kursy.nbp:WynikKursu",
    "eliczydlo.oss.model:OssPozycja",
    "eliczydlo.place.pfron:WplataPfron",
    "eliczydlo.place.zfss:Odpis",
    "eliczydlo.podatki.karty_sytuacji:Krok",
    "eliczydlo.podatki.karty_sytuacji:PodstawaKarty",
    "eliczydlo.podatki.karty_sytuacji:Pytanie",
    "eliczydlo.podatki.karty_sytuacji:Rozstrzygniecie",
    "eliczydlo.podatki.karty_sytuacji:WpisIndeksu",
    "eliczydlo.podatki.maly_podatnik:KursMalego",
    "eliczydlo.podatki.ordynacja:Interpretacja",
    "eliczydlo.podatki.ordynacja:Mdr",
    "eliczydlo.podatki.ordynacja:Pelnomocnictwo",
    "eliczydlo.podatki.ordynacja:Pismo",
    "eliczydlo.podatki.pcc:RozstrzygniecieUmowyPozyczki",
    "eliczydlo.podatki.pit36l_xml:DanePodatnika",
    "eliczydlo.podatki.pit36l_xml:Pozycja",
    "eliczydlo.podatki.pit36l_xml:PozycjaTekstowa",
    "eliczydlo.podatki.pit36l_xml:PozycjeZeznania",
    "eliczydlo.podatki.postepowania:Wpis",
    "eliczydlo.podatki.pit36_ulgi:Darowizna",
    "eliczydlo.podatki.pit36_ulgi:Dziecko",
    "eliczydlo.podatki.pit36_ulgi:UlgaInternet",
    "eliczydlo.podatki.pit36_ulgi:UlgiZeznania",
    "eliczydlo.podatki.pit36_ulgi:WplataIkze",
    "eliczydlo.podatki.wzory_pit36l:WzorPit36L",
    "eliczydlo.rejestr_vat.nabycie:WynikNabycia",
    "eliczydlo.podatki.zaliczki_sposob:PodstawaUproszczona",
    "eliczydlo.terminarz.model:Termin",
    "eliczydlo.uslugi.cit8:Cit8Wynik",
    "eliczydlo.uslugi.os_podatkow:DaneOsiPodatkow",
    "eliczydlo.uslugi.os_podatkow:PozycjaProgu",
    "eliczydlo.uslugi.aktualizacje:WynikSprawdzenia",
    "eliczydlo.uslugi.backup:StanKopii",
    "eliczydlo.uslugi.backup:ZrzutLokalny",
    "eliczydlo.uslugi.bank:WplataZatwierdzenia",
    "eliczydlo.uslugi.bank:WynikDopasowania",
    "eliczydlo.uslugi.bank:WynikImportu",
    "eliczydlo.uslugi.bank:WynikPoprawyRoznicy",
    "eliczydlo.uslugi.bank:WynikRozstrzygniecia",
    "eliczydlo.uslugi.bank:WynikZatwierdzeniaPropozycji",
    "eliczydlo.bank.dopasowanie:ParaBezRoznicyKursowej",
    "eliczydlo.bank.dopasowanie:ZaplataBezZnacznikaMpp",
    "eliczydlo.bank.przelew_zbiorczy:TytulZbiorczy",
    "eliczydlo.uslugi.diagnostyka:PozycjaDiagnostyki",
    "eliczydlo.uslugi.diagnostyka:StanSekretow",
    "eliczydlo.uslugi.diagnostyka:StanSystemu",
    "eliczydlo.uslugi.dokumenty:WynikRejestracji",
    "eliczydlo.uslugi.edeklaracje:WynikWyslania",
    "eliczydlo.uslugi.estonski:Zestawienie",
    "eliczydlo.uslugi.faktury:FakturaNiezaksiegowana",
    "eliczydlo.uslugi.faktury:OdswiezenieWizualizacji",
    "eliczydlo.uslugi.faktury:WykonanaZaliczka",
    "eliczydlo.uslugi.faktury:WynikDokonczenia",
    "eliczydlo.uslugi.faktury:WynikOdpiecia",
    "eliczydlo.uslugi.faktury:WynikWykonaniaZaliczki",
    "eliczydlo.uslugi.faktury:WynikWystawieniaIZaksiegowania",
    "eliczydlo.uslugi.harmonogram:StanAutomatu",
    "eliczydlo.uslugi.ile_odlozyc:DaneIleOdlozyc",
    "eliczydlo.uslugi.ile_odlozyc:DaneZestawieniaRocznego",
    "eliczydlo.uslugi.ile_odlozyc:Skladnik",
    "eliczydlo.uslugi.ile_odlozyc:WierszWplatyKlienta",
    "eliczydlo.uslugi.ile_odlozyc:WierszZestawienia",
    "eliczydlo.uslugi.import_historii:WierszImportu",
    "eliczydlo.uslugi.import_historii:WynikZatwierdzenia",
    "eliczydlo.uslugi.jpk:PodgladV7",
    "eliczydlo.uslugi.jpk:WynikWysylkiIZapisu",
    "eliczydlo.uslugi.kalendarz:KalendarzIcs",
    "eliczydlo.uslugi.kartoteka:WynikPlanow",
    "eliczydlo.uslugi.kartoteka:WynikZnacznikow",
    "eliczydlo.uslugi.kontrahenci:CofnietaZaplata",
    "eliczydlo.uslugi.kontrahenci:FakturaDoSprawdzenia",
    "eliczydlo.uslugi.kontrahenci:PlatnoscDoZaplaty",
    "eliczydlo.uslugi.kursy:WynikUzupelnieniaKursu",
    "eliczydlo.uslugi.kursy:WynikUzupelnieniaKursuSprzedazy",
    "eliczydlo.uslugi.kursy:WynikKursuOryginalu",
    "eliczydlo.klienci.polecenia:WynikWznowienia",
    "eliczydlo.klienci.polecenia:WynikXmlSprawozdania",
    "eliczydlo.klienci.polecenia:GotowoscRoku",
    "eliczydlo.uslugi.kpir:WynikKorektyVatPoUtracie",
    "eliczydlo.uslugi.kpir:WynikOdpisu",
    "eliczydlo.uslugi.kpir:WynikZaksiegowaniaPrzychodu",
    "eliczydlo.uslugi.korekty_vat:TerminVat26",
    "eliczydlo.uslugi.kpir:WynikRemanentu",
    "eliczydlo.uslugi.kpir:WynikRemanentuKoncowego",
    "eliczydlo.uslugi.kpir:WynikZaksiegowaniaZakupu",
    "eliczydlo.uslugi.kpir:WynikZamknieciaRokuIEksportu",
    "eliczydlo.uslugi.kpir:WynikZbyciaSkladnika",
    "eliczydlo.uslugi.ksef:FakturaDoDoslania",
    "eliczydlo.uslugi.ksef:UzupelnienieKolumny3",
    "eliczydlo.uslugi.likwidacja:WynikOgloszenia",
    "eliczydlo.uslugi.likwidacja:WynikOtwarcia",
    "eliczydlo.uslugi.pozyczka_wspolnika:WynikPozyczkiWspolnika",
    "eliczydlo.uslugi.prognoza_gotowki:NaleznoscPrognozy",
    "eliczydlo.uslugi.prognoza_gotowki:OknoPrognozy",
    "eliczydlo.uslugi.prognoza_gotowki:PozycjaBezKwoty",
    "eliczydlo.uslugi.prognoza_gotowki:PrognozaGotowki",
    "eliczydlo.uslugi.prognoza_gotowki:SaldoRachunku",
    "eliczydlo.uslugi.prognoza_gotowki:WplataPrognozy",
    "eliczydlo.uslugi.prognoza_gotowki:ZakupNieoplaccony",
    "eliczydlo.uslugi.pulpit:DanePulpitu",
    "eliczydlo.uslugi.ksef:WynikDosylkiPozycji",
    "eliczydlo.uslugi.ksef:WynikRozstrzygnieciaProby",
    "eliczydlo.uslugi.ksef:ZadeklarowanyPrzypadek",
    "eliczydlo.uslugi.ksiegi_dokumenty:DomkniecieRozrachunku",
    "eliczydlo.uslugi.ksiegi_dokumenty:KursDekretu",
    "eliczydlo.uslugi.ksiegi_dokumenty:PominietaPozycja",
    "eliczydlo.uslugi.ksiegi_dokumenty:WynikDekretacjiFaktury",
    "eliczydlo.uslugi.ksiegi_dokumenty:WynikDekretacjiZakupu",
    "eliczydlo.uslugi.ksiegi_dokumenty:WynikDokonczeniaDekretacji",
    "eliczydlo.uslugi.ksiegi_dokumenty:WynikDomkniecia",
    "eliczydlo.uslugi.ksiegi_dokumenty:WynikWystawieniaIZadekretowania",
    "eliczydlo.uslugi.mail:WynikWysylkiMaila",
    "eliczydlo.uslugi.mail:WynikWysylkiWiadomosci",
    "eliczydlo.uslugi.place:BezZmianyPozycja",
    "eliczydlo.uslugi.place:NieWchodziPozycja",
    "eliczydlo.uslugi.place:PlanPrzeliczeniaListy",
    "eliczydlo.uslugi.place:PlikPit4R",
    "eliczydlo.uslugi.place:PlikPit8ar",
    "eliczydlo.uslugi.place:WierszPit11",
    "eliczydlo.uslugi.place:WynikEkwiwalentu",
    "eliczydlo.uslugi.place:WynikNieobecnosci",
    "eliczydlo.uslugi.place:WynikPit11",
    "eliczydlo.uslugi.place:WynikPrzeliczeniaListy",
    "eliczydlo.uslugi.place:WynikWnioskuWyrownania",
    "eliczydlo.uslugi.place:WynikWplatyPlatnika",
    "eliczydlo.uslugi.place:WynikWystawieniaPit11",
    "eliczydlo.uslugi.place:WynikZasilkuZus",
    "eliczydlo.uslugi.place:WynikZmiany",
    "eliczydlo.uslugi.place:ZablokowanaPit11",
    "eliczydlo.uslugi.place:ZmianaPolaPozycji",
    "eliczydlo.uslugi.place:ZmianaPozycjiListy",
    "eliczydlo.uslugi.place:ZestawienieZfss",
    "eliczydlo.uslugi.podatki:DanePlatnosci",
    "eliczydlo.uslugi.podatki:Zobowiazanie",
    "eliczydlo.uslugi.podatki:WynikZapisuProfilu",
    "eliczydlo.uslugi.podatki:WynikZapisuWplaty",
    "eliczydlo.uslugi.podatki:ZeznaniePit36LXml",
    "eliczydlo.uslugi.podatki:ZeznaniePit36Xml",
    "eliczydlo.uslugi.podatki_lokalne:Decyzja",
    "eliczydlo.uslugi.podatki_lokalne:Rata",
    "eliczydlo.uslugi.czynnosci_cywilnoprawne:Czynnosc",
    "eliczydlo.uslugi.podmiot:OpisSrodowiska",
    "eliczydlo.uslugi.przelew_qr:KodPrzelewu",
    "eliczydlo.uslugi.rejestr_vat:WynikDokumentuWewnetrznego",
    "eliczydlo.uslugi.rejestr_vat:WynikRaportuKasy",
    "eliczydlo.uslugi.rejestr_vat:WynikPrzemieszczenia",
    "eliczydlo.uslugi.rezydencja:Rezydencja",
    "eliczydlo.uslugi.rozliczenie:Artefakt",
    "eliczydlo.uslugi.faktury:FakturaOdrzucona",
    "eliczydlo.uslugi.rozliczenie:PodsumowanieZamkniecia",
    "eliczydlo.uslugi.rozliczenie:Problem",
    "eliczydlo.uslugi.rozliczenie:StanKroku",
    "eliczydlo.uslugi.rozliczenie:EtapWysylki",
    "eliczydlo.uslugi.rozliczenie:PlatnosciMiesiaca",
    "eliczydlo.uslugi.rozliczenie:PozycjaWyliczenia",
    "eliczydlo.uslugi.rozliczenie:PozycjaWysylki",
    "eliczydlo.uslugi.rozliczenie:StanRozliczenia",
    "eliczydlo.uslugi.rozliczenie:WyliczeniaMiesiaca",
    "eliczydlo.uslugi.rozliczenie:WysylkiMiesiaca",
    "eliczydlo.uslugi.rozliczenie:ZobowiazanieDoZaplaty",
    "eliczydlo.uslugi.ryczalt:EwidencjaRyczaltu",
    "eliczydlo.uslugi.ryczalt:PrzychodRyczaltu",
    "eliczydlo.uslugi.ryczalt:WynikJpkEwp",
    "eliczydlo.uslugi.ryczalt:ZeznaniePit28Xml",
    "eliczydlo.uslugi.skrzynka:PozycjaSkrzynki",
    "eliczydlo.uslugi.skrzynka:Skrzynka",
    "eliczydlo.uslugi.sme:PanstwoZwolnienia",
    "eliczydlo.uslugi.sme:Zwolnienie",
    "eliczydlo.uslugi.sme:Przekroczenie",
    "eliczydlo.uslugi.sme:SprzedazUE",
    "eliczydlo.uslugi.sme:StanRoku",
    "eliczydlo.uslugi.zaleglosci:Nieustalone",
    "eliczydlo.uslugi.zaleglosci:Zaleglosc",
    "eliczydlo.uslugi.zaleglosci:Zaleglosci",
    "eliczydlo.uslugi.teka:WynikTeki",
    "eliczydlo.uslugi.ustawienia:DaneFirmy",
    "eliczydlo.uslugi.ustawienia:WynikZapisu",
    "eliczydlo.uslugi.ustawienia:ZmianaUstawienia",
    "eliczydlo.uslugi.vat_rr:WierszRR",
    "eliczydlo.uslugi.vat_rr:WierszRolnika",
    "eliczydlo.uslugi.vat_rr:WynikCofnieciaZaplatyRR",
    "eliczydlo.uslugi.vat_rr:WynikKorektyRR",
    "eliczydlo.uslugi.vat_rr:WynikRR",
    "eliczydlo.uslugi.vat_rr:WynikRozliczeniaKorektyRR",
    "eliczydlo.uslugi.vat_rr:WynikZaplatyRR",
    "eliczydlo.uslugi.vat_ue:WynikInformacji",
    "eliczydlo.rejestr_vat.model:KursOryginaluWpisany",
    "eliczydlo.uslugi.zakupy_zagraniczne:WynikZakupuZagranicznego",
    "eliczydlo.uslugi.wezwania:OstatnieWezwanie",
    "eliczydlo.uslugi.wezwania:PropozycjaWezwania",
    "eliczydlo.uslugi.wezwania:WynikWezwania",
    "eliczydlo.uslugi.wynagrodzenie_platnika:WynikZlozeniaDra",
    "eliczydlo.uslugi.zakonczenie:StanZakonczenia",
    "eliczydlo.uslugi.zakonczenie:WynikSpisu",
    "eliczydlo.dokumenty.umowy:Umowa",
    "eliczydlo.uslugi.umowy:WynikDodania",
    "eliczydlo.uslugi.place:WynikPozycjiListy",
    "eliczydlo.uslugi.place:WynikKorektyUmowy",
    "eliczydlo.uslugi.zakonczenie:WynikZakonczenia",
    "eliczydlo.uslugi.zdarzenia_podmiotu:PotwierdzeniePkd",
    "eliczydlo.uslugi.zdarzenia_podmiotu:Zdarzenie",
    "eliczydlo.uslugi.zus:PlikDraKedu",
    "eliczydlo.uslugi.zus:PlikDraRcaKedu",
    "eliczydlo.uslugi.zus:WymogDraRca",
    "eliczydlo.uslugi.jpk_kr_pd:StanZer",
    "eliczydlo.jpk.kr_pd:PodgladKrPd",
    "eliczydlo.uslugi.jpk_kr_pd:WynikGeneracjiKrPd",
    "eliczydlo.zus.kedu:DaneDraCz2",
    "eliczydlo.podatki.pit8ar:WierszPit8ar",
    "eliczydlo.podatki.wspolnicy:SkladkiWspolnika",
    "eliczydlo.podatki.wspolnicy:Wspolnik",
    "eliczydlo.podatki.wspolnicy:ZaliczkaWspolnika",
    "eliczydlo.uslugi.decyzje_organu:DecyzjaOrganu",
    "eliczydlo.uslugi.decyzje_organu:Rata",
    "eliczydlo.uslugi.dywidenda:WpisWspolnika",
    "eliczydlo.uslugi.dywidenda:WynikDywidendy",
    "eliczydlo.uslugi.dywidenda:WynikOdsetek",
    "eliczydlo.uslugi.estonski:Podstawa",
    "eliczydlo.uslugi.estonski:StatusRoku",
    "eliczydlo.uslugi.estonski:WynikCit8E",
    "eliczydlo.uslugi.estonski:WynikPodstawy",
    "eliczydlo.uslugi.estonski:Zawiadomienie",
    "eliczydlo.uslugi.formularz_faktury:PozycjaPropozycji",
    "eliczydlo.uslugi.formularz_faktury:PropozycjaFaktury",
    "eliczydlo.uslugi.ksiegi_dokumenty:RuchZaliczkiZWyciagu",
    "eliczydlo.uslugi.przeksztalcenie:StanPrzeksztalcenia",
    "eliczydlo.uslugi.przeksztalcenie:WynikKorekty",
    "eliczydlo.uslugi.przeksztalcenie:WynikPrzeksztalcenia",
    "eliczydlo.uslugi.rachunek_vat:ObnizenieVat",
    "eliczydlo.uslugi.rachunek_vat:WniosekRachunekVat",
    "eliczydlo.uslugi.rachunek_vat:WynikObnizenia",
    "eliczydlo.uslugi.vat_kasowy:ZaplataReczna",
    "eliczydlo.uslugi.zawieszenie:Zawieszenie",
    "eliczydlo.uslugi.zus:PlikZgloszeniaKedu",
    "eliczydlo.wyposazenie.model:Wyposazenie",
)

#: Wyjątki odtwarzane jako ta sama klasa, jako `(modul:Klasa, tryb)`.
#: Tryb `atrybuty`: argumenty i atrybuty instancji przechodzą przez kodek,
#: a obiekt powstaje bez wołania `__init__` (część klas ma konstruktor o
#: innych parametrach niż `args`, np. `BladFormularzaFakturyError(pole,
#: komunikat, pozycja)`). Tryb `komunikat`: klasa składana z samego tekstu, bo jej
#: atrybutów nie da się przesłać (`httpx` trzyma tam obiekt `request`,
#: `sqlite3` kody błędów C).
#: Klasa, którą ekran sprawdza przez `isinstance`, musi tu być razem ze
#: wszystkimi swoimi podklasami z `eliczydlo.*` (pilnuje tego test).
_WYJATKI: tuple[tuple[str, str], ...] = (
    ("builtins:RuntimeError", "atrybuty"),
    ("builtins:ValueError", "atrybuty"),
    ("sqlite3:DatabaseError", "komunikat"),
    ("sqlite3:OperationalError", "komunikat"),
    ("httpx:RequestError", "komunikat"),
    ("httpx:DecodingError", "komunikat"),
    ("httpx:TooManyRedirects", "komunikat"),
    ("httpx:TransportError", "komunikat"),
    ("httpx:TimeoutException", "komunikat"),
    ("httpx:ConnectTimeout", "komunikat"),
    ("httpx:ReadTimeout", "komunikat"),
    ("httpx:WriteTimeout", "komunikat"),
    ("httpx:PoolTimeout", "komunikat"),
    ("httpx:NetworkError", "komunikat"),
    ("httpx:ConnectError", "komunikat"),
    ("httpx:ReadError", "komunikat"),
    ("httpx:WriteError", "komunikat"),
    ("httpx:CloseError", "komunikat"),
    ("httpx:ProtocolError", "komunikat"),
    ("httpx:LocalProtocolError", "komunikat"),
    ("httpx:RemoteProtocolError", "komunikat"),
    ("httpx:ProxyError", "komunikat"),
    ("httpx:UnsupportedProtocol", "komunikat"),
    ("eliczydlo.bledy:BladProgramuError", "atrybuty"),
    ("eliczydlo.bledy:BackupError", "atrybuty"),
    ("eliczydlo.bledy:BankError", "atrybuty"),
    ("eliczydlo.bledy:BazaError", "atrybuty"),
    ("eliczydlo.bledy:BladFormularzaFakturyError", "atrybuty"),
    ("eliczydlo.bledy:DeklaracjeError", "atrybuty"),
    ("eliczydlo.bledy:KonfiguracjaError", "atrybuty"),
    ("eliczydlo.bledy:KsiegiError", "atrybuty"),
    ("eliczydlo.bledy:KpirError", "atrybuty"),
    ("eliczydlo.bledy:NieprawidloweDaneError", "atrybuty"),
    ("eliczydlo.ksef.dosylka:FakturaObsluzonaPrzezInny", "atrybuty"),
    ("eliczydlo.uslugi.ksef:DosylkaPrzerwanaError", "atrybuty"),
    ("eliczydlo.uslugi.sme:BrakKursuEbcWaluty", "atrybuty"),
    ("eliczydlo.bledy:OdpytywanieUPOError", "atrybuty"),
    ("eliczydlo.bledy:OknoError", "atrybuty"),
    ("eliczydlo.bledy:OssError", "atrybuty"),
    ("eliczydlo.bledy:VatJpkError", "atrybuty"),
    ("eliczydlo.jpk.pkpir:BrakDanychKontrahenta", "atrybuty"),
    ("eliczydlo.bledy:VatUeError", "atrybuty"),
    ("eliczydlo.bledy:DokumentyError", "atrybuty"),
    ("eliczydlo.bledy:InicjacjaError", "atrybuty"),
    ("eliczydlo.bledy:KodekZdalnyError", "atrybuty"),
    ("eliczydlo.bledy:KolejkaError", "atrybuty"),
    ("eliczydlo.bledy:KontoError", "atrybuty"),
    ("eliczydlo.bledy:PrzeniesienieError", "atrybuty"),
    ("eliczydlo.bledy:RejestrError", "atrybuty"),
    ("eliczydlo.bledy:SekretyError", "atrybuty"),
    ("eliczydlo.bledy:UstawieniaError", "atrybuty"),
    ("eliczydlo.bledy:WynikNierozstrzygniety", "atrybuty"),
    ("eliczydlo.bledy:PodatkiError", "atrybuty"),

    ("eliczydlo.bledy:DuplikatDokumentuError", "atrybuty"),
    ("eliczydlo.bledy:FakturaOdrzuconaError", "atrybuty"),
    ("eliczydlo.bledy:FakturyError", "atrybuty"),
    ("eliczydlo.bledy:KsefError", "atrybuty"),
    ("eliczydlo.podatki.skladki_spoleczne:OdmowaMiesiacaRecznego", "atrybuty"),
    ("eliczydlo.faktury.odtworz:ZakupXmlError", "atrybuty"),
    ("eliczydlo.bledy:RozliczenieError", "atrybuty"),
    ("eliczydlo.core.plik_wyniku:PlikWynikuError", "atrybuty"),
    # Okno sprawdza ją `isinstance` (kreator faktury), więc test rejestru wymaga jej tu tak samo jak
    # klas z `bledy`. Odtwarzana z `kod` i treścią przez ten sam tryb `atrybuty`.
    ("eliczydlo.klienci.zdalny_klient:OdmowaSerweraError", "atrybuty"),
)


def skrot_rejestru() -> str:
    """Skrót kompilacji okna zdalnego: pierwsze 12 znaków SHA-256 po POSORTOWANYCH opisach tego, co
    łącze przenosi i wykonawca woła: pól dataclassów z `_DANE`, wpisów `_WYJATKI` (`modul:Klasa` z
    trybem) oraz sygnatur adapterów z `ZAPISY` i `ODCZYTY_SERWERA`. Dopisane pole wyniku albo zmieniony
    parametr adaptera bez zmiany kompilacji zmienia skrót, więc inna kompilacja nie dostaje tego samego.

    Okno i serwer tej samej kompilacji mają identyczny rejestr kodeka i adaptery, więc i identyczny
    skrót; różnica albo brak pola `skrot_rejestru` po drugiej stronie znaczy dwie różne kompilacje
    programu i jest odmową rozjazdu wersji, nie tolerancją."""
    opisy = (*_opisy_pol(), *(f"{opis}|{tryb}" for opis, tryb in _WYJATKI), *_opisy_adapterow())
    skrot = hashlib.sha256()
    for wpis in sorted(opisy):
        skrot.update(wpis.encode("utf-8"))
        skrot.update(b"\n")
    return skrot.hexdigest()[:12]


def _opisy_pol() -> tuple[str, ...]:
    """Nazwa i adnotacja każdego pola każdego dataclassu z `_DANE`. Dopisane pole to inny kodek, a nie ten sam."""
    return tuple(
        f"{opis}|pole|{pole.name}|{pole.type!r}" for opis in _DANE for pole in fields(_wczytaj_klase(opis))
    )


def _opisy_adapterow() -> tuple[str, ...]:
    """Sygnatura każdego adaptera z `ZAPISY` i `ODCZYTY_SERWERA`: wykonawca wiąże argumenty po niej.

    Import lokalny: moduły klienta leżą wyżej w łańcuchu importów niż ten kodek."""
    from eliczydlo.klienci import polecenia, zdalne

    wynik: list[str] = []
    for nazwa in sorted((*zdalne.ZAPISY, *zdalne.ODCZYTY_SERWERA)):
        adapter = getattr(polecenia, nazwa, None)
        if not inspect.isfunction(adapter):
            wynik.append(f"adapter|{nazwa}|brak")
            continue
        sygnatura = inspect.signature(adapter)
        parametry = ",".join(_opis_parametru(p) for p in sygnatura.parameters.values())
        wynik.append(f"adapter|{nazwa}|({parametry})->{sygnatura.return_annotation!r}")
    return tuple(wynik)


def _opis_parametru(parametr: inspect.Parameter) -> str:
    domyslna = "" if parametr.default is inspect.Parameter.empty else f"={_opis_wartosci(parametr.default)}"
    return f"{parametr.kind.name}:{parametr.name}:{parametr.annotation!r}{domyslna}"


def _opis_wartosci(wartosc: object) -> str:
    """Wartość domyślna bez adresu obiektu w tekście: proste typy po treści, reszta po nazwie typu. Adres
    zmieniałby skrót przy każdym uruchomieniu."""
    if wartosc is None or isinstance(wartosc, (bool, int, float, str, Decimal, date)):
        return repr(wartosc)
    return type(wartosc).__qualname__


def nazwa_typu(klasa: type) -> str:
    """Pełna nazwa klasy w wiadomości: `modul.Klasa` (`builtins.ValueError`)."""
    return f"{klasa.__module__}.{klasa.__qualname__}"


def _wczytaj_klase(opis: str) -> type:
    modul, nazwa = opis.split(":")
    klasa: type = getattr(importlib.import_module(modul), nazwa)
    if nazwa_typu(klasa) != f"{modul}.{nazwa}":
        raise KodekZdalnyError(
            f"Rejestr kodeka wskazuje {opis}, ale klasa jest zdefiniowana jako "
            f"{nazwa_typu(klasa)}. Wpisz moduł, w którym klasa jest zdefiniowana.", kod="kodek.rejestr_rozjazd_modulu"
        )
    return klasa


@functools.cache
def _dane() -> dict[str, type]:
    """Dataclassy z rejestru po pełnej nazwie; budowane przy pierwszym użyciu,
    żeby import kodeka nie ciągnął całej domeny."""
    wynik: dict[str, type] = {}
    for opis in _DANE:
        klasa = _wczytaj_klase(opis)
        if not is_dataclass(klasa):
            raise KodekZdalnyError(f"Rejestr kodeka: {opis} nie jest dataclassą.", kod="kodek.rejestr_nie_dataclassa")
        wynik[nazwa_typu(klasa)] = klasa
    if len(wynik) != len(_DANE):
        raise KodekZdalnyError("Rejestr dataclass kodeka ma powtórzone wpisy.", kod="kodek.rejestr_dataclass_powtorzenie")
    return wynik


@functools.cache
def _wyjatki() -> dict[str, tuple[type[BaseException], str]]:
    wynik: dict[str, tuple[type[BaseException], str]] = {}
    for opis, tryb in _WYJATKI:
        klasa = _wczytaj_klase(opis)
        if not issubclass(klasa, BaseException):
            raise KodekZdalnyError(f"Rejestr kodeka: {opis} nie jest wyjątkiem.", kod="kodek.rejestr_nie_wyjatek")
        wynik[nazwa_typu(klasa)] = (klasa, tryb)
    if len(wynik) != len(_WYJATKI):
        raise KodekZdalnyError("Rejestr wyjątków kodeka ma powtórzone wpisy.", kod="kodek.rejestr_wyjatki_powtorzenie")
    return wynik


def klasy_danych() -> tuple[type, ...]:
    """Klasy z rejestru dataclass (dla testów i diagnostyki)."""
    return tuple(_dane().values())


def klasy_wyjatkow() -> tuple[type[BaseException], ...]:
    """Klasy z rejestru wyjątków (dla testów i diagnostyki)."""
    return tuple(klasa for klasa, _ in _wyjatki().values())


def _sciezka_serwera(tekst: str, system: str = os.name) -> PurePath:
    return Path(tekst) if system == "posix" else PurePosixPath(tekst)


def _sciezka_windows(tekst: str, system: str = os.name) -> PurePath:
    return Path(tekst) if system == "nt" else PureWindowsPath(tekst)


def _znacznik(nazwa: str, wartosc: Any) -> dict[str, Any]:
    return {_ZNACZNIK: nazwa, "v": wartosc}


def zakoduj(wartosc: Any) -> Any:
    """Wartość Pythona jako struktura gotowa do `json.dumps`.

    Odmowa (`KodekZdalnyError`): typ spoza rejestru, `float`,
    `Decimal` nieskończony albo `NaN`. Wyjątek (instancja `BaseException`)
    idzie jak w `zakoduj_wyjatek`."""
    typ = type(wartosc)
    if wartosc is None or typ in (bool, int, str):
        return wartosc
    if typ is Decimal:
        if not wartosc.is_finite():
            raise KodekZdalnyError(f"Decimal nieskończony albo NaN ({wartosc}) nie jest kwotą.", kod="kodek.typ_nieobslugiwany")
        return _znacznik("decimal", format(wartosc, "f"))
    if typ is datetime:
        return _znacznik("datetime", wartosc.isoformat())
    if typ is date:
        return _znacznik("date", wartosc.isoformat())
    if typ is Fraction:
        return _znacznik("ulamek", f"{wartosc.numerator}/{wartosc.denominator}")
    if typ is bytes:
        return _znacznik("bytes", base64.b64encode(wartosc).decode("ascii"))
    if typ is list:
        return [zakoduj(x) for x in wartosc]
    if typ is tuple:
        return _znacznik("tuple", [zakoduj(x) for x in wartosc])
    if typ is frozenset:
        if not all(type(x) is str for x in wartosc):
            raise KodekZdalnyError(
                "Zbiór przechodzi przez łącze wyłącznie jako zbiór napisów (np. kody GTU).", kod="kodek.typ_nieobslugiwany"
            )
        return _znacznik("frozenset", sorted(wartosc))
    if typ is dict:
        return _znacznik("dict", [[zakoduj(k), zakoduj(v)] for k, v in wartosc.items()])
    if typ is sqlite3.Row:
        return _znacznik("dict", [[zakoduj(k), zakoduj(wartosc[k])] for k in wartosc.keys()])
    if isinstance(wartosc, PureWindowsPath):
        return _znacznik("path_windows", str(wartosc))
    if isinstance(wartosc, PurePosixPath):
        return _znacznik("path_posix", wartosc.as_posix())
    if isinstance(wartosc, BaseException):
        return zakoduj_wyjatek(wartosc)
    if is_dataclass(wartosc) and not isinstance(wartosc, type):
        nazwa = nazwa_typu(typ)
        if _dane().get(nazwa) is not typ:
            raise KodekZdalnyError(
                f"Typ {nazwa} nie jest w rejestrze kodeka zdalnego; dopisz go do _DANE.", kod="kodek.typ_nieobslugiwany"
            )
        return {
            _ZNACZNIK: "dc",
            "k": nazwa,
            "v": {p.name: zakoduj(getattr(wartosc, p.name)) for p in fields(wartosc)},
        }
    if typ is float:
        raise KodekZdalnyError(
            "Liczba zmiennoprzecinkowa nie przechodzi przez łącze: kwoty idą jako Decimal.", kod="kodek.typ_nieobslugiwany"
        )
    raise KodekZdalnyError(
        f"Typ {nazwa_typu(typ)} nie jest obsługiwany przez kodek zdalny.", kod="kodek.typ_nieobslugiwany"
    )


def zakoduj_wyjatek(wyjatek: BaseException) -> dict[str, Any]:
    """Wyjątek jako `{$t: exc, typ, tresc, notatki, args, atrybuty}`.

    `args` i `atrybuty` są `None`, gdy klasy nie ma w rejestrze albo gdy
    któregoś z nich nie da się zakodować; wtedy odbiorca zbuduje
    `OdmowaZdalnaError`. Ta funkcja sama nigdy nie odmawia: odmowa
    zakodowania ukryłaby prawdziwy wyjątek."""
    notatki = [str(n) for n in getattr(wyjatek, "__notes__", ())]
    wynik: dict[str, Any] = {
        _ZNACZNIK: "exc",
        "typ": "",
        "tresc": "",
        "notatki": notatki,
        "args": None,
        "atrybuty": None,
    }
    if isinstance(wyjatek, OdmowaZdalnaError):
        wynik["typ"], wynik["tresc"] = wyjatek.typ, wyjatek.tresc
        return wynik
    typ = type(wyjatek)
    nazwa = nazwa_typu(typ)
    wynik["typ"], wynik["tresc"] = nazwa, str(wyjatek)
    wpis = _wyjatki().get(nazwa)
    if wpis is None or wpis[0] is not typ:
        return wynik
    if wpis[1] == "komunikat":
        wynik["args"], wynik["atrybuty"] = [], {}
        return wynik
    try:
        wynik["args"] = [zakoduj(a) for a in wyjatek.args]
        wynik["atrybuty"] = {
            nazwa_atrybutu: zakoduj(v)
            for nazwa_atrybutu, v in vars(wyjatek).items()
            if nazwa_atrybutu != "__notes__"
        }
    except KodekZdalnyError:
        wynik["args"] = wynik["atrybuty"] = None
    return wynik


def _odtworz_wyjatek(
    klasa: type[BaseException], tryb: str, tresc: str, args: list[Any], atrybuty: dict[str, Any]
) -> BaseException:
    if tryb == "komunikat":
        obiekt = klasa(tresc)
    else:
        obiekt = klasa.__new__(klasa)
        BaseException.__init__(obiekt, *[odkoduj(a) for a in args])
        for nazwa, wartosc in atrybuty.items():
            if not nazwa.isidentifier() or nazwa.startswith("__"):
                raise KodekZdalnyError(f"Niedozwolona nazwa atrybutu wyjątku: {nazwa!r}.", kod="kodek.nieprawidlowa_wiadomosc")
            setattr(obiekt, nazwa, odkoduj(wartosc))
    if str(obiekt) != tresc:
        raise KodekZdalnyError("Odtworzony wyjątek ma inną treść niż oryginał.", kod="kodek.nieprawidlowa_wiadomosc")
    return obiekt


def odkoduj_wyjatek(dane: dict[str, Any]) -> BaseException:
    """Odwrotność `zakoduj_wyjatek`. Zawsze zwraca wyjątek (nie podnosi go);
    klasa spoza rejestru albo nie do odtworzenia daje `OdmowaZdalnaError`."""
    if not isinstance(dane, dict) or set(dane) != {_ZNACZNIK, "typ", "tresc", "notatki", "args", "atrybuty"}:
        raise KodekZdalnyError("Wyjątek ma niepoprawny kształt wiadomości.", kod="kodek.nieprawidlowa_wiadomosc")
    typ, tresc, notatki = dane["typ"], dane["tresc"], dane["notatki"]
    if (
        not isinstance(typ, str)
        or not isinstance(tresc, str)
        or not isinstance(notatki, list)
        or not all(isinstance(n, str) for n in notatki)
    ):
        raise KodekZdalnyError("Wyjątek ma niepoprawne pola typ, tresc albo notatki.", kod="kodek.nieprawidlowa_wiadomosc")
    obiekt: BaseException | None = None
    wpis = _wyjatki().get(typ)
    args, atrybuty = dane["args"], dane["atrybuty"]
    if wpis is not None and isinstance(args, list) and isinstance(atrybuty, dict):
        try:
            obiekt = _odtworz_wyjatek(wpis[0], wpis[1], tresc, args, atrybuty)
        # Każdy powód nieudanego odtworzenia kończy się jawną odmową niżej.
        except Exception:  # noqa: BLE001
            obiekt = None
    if obiekt is None:
        obiekt = OdmowaZdalnaError(typ, tresc)
    for notatka in notatki:
        obiekt.add_note(notatka)
    return obiekt


def _wymagaj(dane: dict[str, Any], klucze: set[str]) -> None:
    if set(dane) != klucze:
        raise KodekZdalnyError(
            f"Obiekt {dane.get(_ZNACZNIK)!r} ma klucze {sorted(dane)}, oczekiwano {sorted(klucze)}.", kod="kodek.nieprawidlowa_wiadomosc"
        )


def _napis(dane: dict[str, Any]) -> str:
    wartosc = dane["v"]
    if not isinstance(wartosc, str):
        raise KodekZdalnyError(f"Obiekt {dane[_ZNACZNIK]!r} wymaga napisu.", kod="kodek.nieprawidlowa_wiadomosc")
    return wartosc


def _data(tekst: str, konstruktor: Any) -> Any:
    try:
        wynik = konstruktor(tekst)
    except ValueError as blad:
        raise KodekZdalnyError(f"Zła data {tekst!r}.", kod="kodek.nieprawidlowa_wiadomosc") from blad
    if wynik.isoformat() != tekst:
        raise KodekZdalnyError(f"Data {tekst!r} nie ma postaci kanonicznej.", kod="kodek.nieprawidlowa_wiadomosc")
    return wynik


def odkoduj(struktura: Any) -> Any:
    """Odwrotność `zakoduj`. Odmowa: `KodekZdalnyError`."""
    typ = type(struktura)
    if struktura is None or typ in (bool, int, str):
        return struktura
    if typ is list:
        return [odkoduj(x) for x in struktura]
    if typ is not dict:
        raise KodekZdalnyError(
            f"Wiadomość zawiera wartość typu {typ.__name__}; kwoty i liczby niecałkowite nie przechodzą przez łącze.", kod="kodek.nieprawidlowa_wiadomosc"
        )
    znacznik = struktura.get(_ZNACZNIK)
    if znacznik == "exc":
        return odkoduj_wyjatek(struktura)
    if znacznik == "dc":
        _wymagaj(struktura, {_ZNACZNIK, "k", "v"})
        klasa = _dane().get(struktura["k"]) if isinstance(struktura["k"], str) else None
        pola = struktura["v"]
        if klasa is None:
            raise KodekZdalnyError(
                f"Typ {struktura['k']!r} nie jest w rejestrze kodeka zdalnego.", kod="kodek.nieprawidlowa_wiadomosc"
            )
        if not isinstance(pola, dict) or set(pola) != {p.name for p in fields(klasa)}:
            raise KodekZdalnyError(
                f"Pola {struktura['k']} nie zgadzają się z definicją klasy (rozjazd wersji programu?).", kod="kodek.nieprawidlowa_wiadomosc"
            )
        wartosci = {nazwa: odkoduj(v) for nazwa, v in pola.items()}
        obiekt = klasa(**{p.name: wartosci[p.name] for p in fields(klasa) if p.init})
        for p in fields(klasa):
            if not p.init:
                object.__setattr__(obiekt, p.name, wartosci[p.name])
        return obiekt
    if not isinstance(znacznik, str):
        raise KodekZdalnyError("Słownik bez znacznika typu nie jest poprawną wiadomością.", kod="kodek.nieprawidlowa_wiadomosc")
    _wymagaj(struktura, {_ZNACZNIK, "v"})
    if znacznik == "decimal":
        tekst = _napis(struktura)
        if _KWOTA.fullmatch(tekst) is None:
            raise KodekZdalnyError(
                f"Kwota {tekst!r} nie jest dokładną liczbą dziesiętną (bez wykładnika, znaku plus, NaN, Infinity).", kod="kodek.nieprawidlowa_wiadomosc"
            )
        return Decimal(tekst)
    if znacznik == "date":
        return _data(_napis(struktura), date.fromisoformat)
    if znacznik == "datetime":
        return _data(_napis(struktura), datetime.fromisoformat)
    if znacznik == "ulamek":
        licznik, _, mianownik = _napis(struktura).partition("/")
        if not (licznik.lstrip("-").isdigit() and mianownik.isdigit() and int(mianownik) > 0):
            raise KodekZdalnyError("Zły zapis ułamka (licznik/mianownik).", kod="kodek.nieprawidlowa_wiadomosc")
        return Fraction(int(licznik), int(mianownik))
    if znacznik == "bytes":
        try:
            return base64.b64decode(_napis(struktura), validate=True)
        except binascii.Error as blad:
            raise KodekZdalnyError("Zły zapis bajtów (base64).", kod="kodek.nieprawidlowa_wiadomosc") from blad
    if znacznik == "path_posix":
        return _sciezka_serwera(_napis(struktura))
    if znacznik == "path_windows":
        return _sciezka_windows(_napis(struktura))
    if znacznik == "tuple":
        if type(struktura["v"]) is not list:
            raise KodekZdalnyError("Krotka wymaga listy.", kod="kodek.nieprawidlowa_wiadomosc")
        return tuple(odkoduj(x) for x in struktura["v"])
    if znacznik == "frozenset":
        elementy = struktura["v"]
        if type(elementy) is not list or any(type(x) is not str for x in elementy) or elementy != sorted(set(elementy)):
            raise KodekZdalnyError(
                "Zbiór napisów wymaga listy napisów rosnąco, bez powtórzeń.", kod="kodek.nieprawidlowa_wiadomosc"
            )
        return frozenset(elementy)
    if znacznik == "dict":
        pary = struktura["v"]
        if type(pary) is not list or any(type(p) is not list or len(p) != 2 for p in pary):
            raise KodekZdalnyError("Słownik wymaga listy par.", kod="kodek.nieprawidlowa_wiadomosc")
        try:
            return {odkoduj(k): odkoduj(v) for k, v in pary}
        except TypeError as blad:
            raise KodekZdalnyError("Klucz słownika nie jest haszowalny.", kod="kodek.nieprawidlowa_wiadomosc") from blad
    raise KodekZdalnyError(f"Nieznany znacznik typu {znacznik!r}.", kod="kodek.nieprawidlowa_wiadomosc")


def do_json(wartosc: Any) -> str:
    """Wartość jako jedna linia JSON (bez znaków nowej linii, bez `NaN`)."""
    return json.dumps(zakoduj(wartosc), ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _odrzuc_liczbe(tekst: str) -> Any:
    raise KodekZdalnyError(
        f"Liczba {tekst} w wiadomości: kwoty i liczby niecałkowite nie przechodzą przez łącze.", kod="kodek.nieprawidlowa_wiadomosc"
    )


def z_json(tekst: str) -> Any:
    """Odwrotność `do_json`. Każda liczba z kropką albo wykładnikiem, `NaN`
    i `Infinity` to odmowa (`KodekZdalnyError`)."""
    try:
        struktura = json.loads(tekst, parse_float=_odrzuc_liczbe, parse_constant=_odrzuc_liczbe)
    except json.JSONDecodeError as blad:
        raise KodekZdalnyError(f"Wiadomość nie jest poprawnym JSON: {blad}", kod="kodek.nieprawidlowa_wiadomosc") from blad
    return odkoduj(struktura)
