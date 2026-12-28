
"""Ładowanie `config.toml` z katalogu głównego repo.

`config.toml` trzyma wyłącznie dane jawne (NIP, ścieżki, adresy API
środowisk KSeF) — sekrety leżą poza repo, patrz `core.sekrety`
.
"""

from __future__ import annotations

from eliczydlo.bledy import KonfiguracjaError

import os
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlsplit


#: Hosty bramki e-Dokumenty MF z configu wydania 0.1.0 (`[jpk.bramka]`). Kod
#: dokleja do adresu `/api/Storage/...`, więc stary wpis z `/api` na końcu ma ten
#: sam host. Taki adres nie jest podmieniany po cichu, tylko odrzucany.
JPK_BRAMKA_STARE_HOSTY = frozenset({"bramka-test.jpk.mf.gov.pl", "bramka.jpk.mf.gov.pl"})
#: Adresy bramki z szablonu nowego configu (`uslugi/inicjacja.py`, `SZABLON_CONFIG`).
JPK_BRAMKA_ADRESY: dict[str, str] = {
    "test": "https://test-e-dokumenty.mf.gov.pl",
    "prod": "https://e-dokumenty.mf.gov.pl",
}


#: Zmienna środowiskowa ze ścieżką DO PLIKU config.toml — trzeci
#: szczebel pierwszeństwa w `wczytaj` (patrz docstring tej funkcji).
ZMIENNA_SRODOWISKOWA_CONFIG = "ELICZYDLO_CONFIG"

#: Katalog spakowanych schem XSD WEWNĄTRZ pakietu — domyślna wartość dla
#: `Konfiguracja.sciezka("xsd")`, gdy `config.toml [sciezki]` nie ma klucza
# `xsd` (schemy przeniesione z `src/tests/xsd/`, które
#: `[tool.setuptools.packages.find]` nigdy nie pakowało, do
#: `eliczydlo/core/schematy_xsd/`). Ten sam wzorzec co `core.db.
#: MIGRACJE_DIR = Path(__file__).parent / "migrations"`, które już działa
#: poprawnie po instalacji: `Path(__file__)` wskazuje na plik
#: ZAINSTALOWANEGO pakietu, nie na katalog źródeł repo, więc ścieżka jest
#: poprawna zarówno w edytowalnej instalacji jak i w kole zbudowanym do
#: dystrybucji — pod warunkiem że katalog jest wymieniony w
#: `[tool.setuptools.package-data]` (pyproject.toml), inaczej byłby pusty
#: w zbudowanym kole (dokładnie ten defekt, który zgłosiła dystrybucja2).
SCHEMATY_XSD_DOMYSLNE = Path(__file__).parent / "schematy_xsd"

# Dopuszczalne wartości `config.toml [firma] forma_prawna`. Każda nowa forma
#: pociąga własną gałąź szablonu `config.toml` i własną odpowiedź na pytanie
#: „jaką księgę prowadzi".
FORMY_PRAWNE: tuple[str, ...] = ("jdg", "sp_zoo", "sp_cywilna")

#: Jaką księgę prowadzi podmiot danej formy prawnej. To jest MAPA, nie
#: łańcuch `if`-ów, i leży tutaj (a nie w `uslugi/`) świadomie: jest
#: odczytem cechy podmiotu, a nie rozgałęzieniem zachowania. Rozgałęzienie
#: zachowania — którą procedurę uruchomić, który ekran pokazać — zostaje w
# warstwie usług i w nawigacji GUI, zgodnie z.
#: Spółka cywilna prowadzi KPiR (art. 24a ust. 1 ustawy o PIT), jak JDG, ale
#: PIT za nią płacą wspólnicy. Tor KPiR jest więc ten sam, a odmowy podatku
#: dochodowego osoby fizycznej rozstrzyga `forma_prawna` w `uslugi.kpir`.
RODZAJ_KSIEGI: dict[str, str] = {
    "jdg": "kpir",
    "sp_zoo": "ksiegi_handlowe",
    "sp_cywilna": "kpir",
}

#: Wartość pola `producent` nagłówka KEDU deklaracji ZUS DRA, gdy config
#: instancji nie podaje `[zus] producent_programu` (patrz
#: `Konfiguracja.zus_producent_programu`). To domena projektu według
#: `strona/CNAME` i `AGENTS.md` — nie placeholder `kowalski.example`,
#: który został w kodzie po zanonimizowaniu poprzedniej instancji
#: przy przenoszeniu kodu do repozytorium publicznego.
PRODUCENT_PROGRAMU_DOMYSLNY = "eliczydlo.pl"

#: `t_NazwaSkrocona_31` w `core/schematy_xsd/kedu_5_7.xsd` (`maxLength` 31).
NAZWA_SKROCONA_LIMIT_ZNAKOW = 31

#: Górna długość pola `producent` nagłówka KEDU: `maxLength` typu
#: `t_program_producent` w `core/schematy_xsd/kedu_5_7.xsd` (tam też
#: `minLength` 1; schemy trzymamy w postaci wydanej przez organ, więc
#: limitu nie dopisujemy do XSD, tylko czytamy go stąd).
PRODUCENT_PROGRAMU_LIMIT_ZNAKOW = 64


def _nip_pracodawcy_poprawny(wpis: object) -> bool:
    """Prawda, gdy wpis to napis z dokładnie 10 cyframi po odrzuceniu pozostałych znaków (kreski, spacje)."""
    if not isinstance(wpis, str):
        return False
    return sum(1 for znak in wpis if znak.isascii() and znak.isdigit()) == 10


def _znaki_xml_ok(tekst: str) -> bool:
    """Prawda, gdy każdy znak `tekst` wolno wpisać w treść dokumentu XML
    1.0 (produkcja `[2] Char`: tabulator, końce linii, znaki od spacji
    w górę, bez surogatów) — treść `[zus] producent_programu` trafia
    wprost do elementu tekstowego pliku KEDU."""
    for znak in tekst:
        kod = ord(znak)
        if not (
            kod in (0x09, 0x0A, 0x0D)
            or 0x20 <= kod <= 0xD7FF
            or 0xE000 <= kod <= 0xFFFD
            or 0x10000 <= kod <= 0x10FFFF
        ):
            return False
    return True


def znajdz_katalog_glowny(start: Path | None = None) -> Path:
    """Idzie w górę od `start` (domyślnie: lokalizacja tego pliku) aż
    znajdzie katalog zawierający `config.toml` — to jest katalog główny repo.
    """
    aktualny = (start or Path(__file__)).resolve()
    for kandydat in [aktualny, *aktualny.parents]:
        if (kandydat / "config.toml").is_file():
            return kandydat
    raise KonfiguracjaError(
        "Nie znaleziono config.toml w żadnym katalogu nadrzędnym "
        f"względem {aktualny}", kod="konfiguracja.brak_pliku"
    )


@dataclass(frozen=True)
class Konfiguracja:
    katalog_glowny: Path
    #: Surowy wynik `tomllib.load`. `Any` w wartościach jest tu uczciwe:
    #: TOML nie ma schematu, więc typ każdego pola znamy dopiero w
    #: konkretnej właściwości niżej — i dlatego każda z nich adnotuje
    #: zmienną lokalną, zamiast pozwolić `Any` wyciec do wywołującego.
    dane_surowe: dict[str, Any]
    #: PLIK, z którego ta konfiguracja została wczytana. `None` znaczy
    #: „zbudowana wprost, bez pliku" (tak robi połowa testów) — wtedy
    #: `plik_config` niżej wskazuje `config.toml` w katalogu głównym.
    #: Potrzebne tam, gdzie program ma powiedzieć INNEMU procesowi, którą
    #: konfiguracją ma się posłużyć: `uslugi.harmonogram.polecenie_
    #: rejestracji` wstawia to w `--config` zadania Harmonogramu Windows.
    sciezka_config: Path | None = None

    @property
    def plik_config(self) -> Path:
        """Ścieżka do `config.toml` tej konfiguracji.

        `wczytaj` ustawia `sciezka_config` we wszystkich czterech
        szczeblach pierwszeństwa, więc dla konfiguracji wczytanej z dysku
        to jest DOKŁADNIE ten plik — także wtedy, gdy nazywa się inaczej
        niż `config.toml` (`--config C:\\gdzies\\firma-b.toml`). Fallback
        na `katalog_glowny / "config.toml"` obsługuje konfiguracje
        zbudowane w pamięci."""
        return self.sciezka_config or self.katalog_glowny / "config.toml"

    @property
    def firma_nip(self) -> str:
        nip: str = self.dane_surowe["firma"]["nip"]
        return nip

    @property
    def firma_regon(self) -> str | None:
        """`[firma] regon` jako tekst (TOML bez cudzysłowu daje liczbę),
        albo `None`, gdy pusty. Poza 9 i 14 cyframi odmowa z nazwą klucza."""
        surowy = self.dane_surowe.get("firma", {}).get("regon")
        regon = "" if surowy is None else str(surowy).strip()
        if not regon:
            return None
        if not (regon.isascii() and regon.isdigit() and len(regon) in (9, 14)):
            raise KonfiguracjaError(
                "config.toml [firma] regon: REGON ma 9 albo 14 cyfr, wpisz go "
                "w cudzysłowie.", kod="konfiguracja.firma_regon"
            )
        return regon

    @property
    def bank_csv_sekcja(self) -> dict[str, Any] | None:
        """Sekcja `[bank_csv]` config.toml: nazwy kolumn własnego profilu wyciągu CSV.

        Brak sekcji to `None` i wtedy wyciąg idzie profilem domyślnym. Nazwy pól i ich
        walidację zna `bank.csv_import.profil_z_sekcji`, nie ta właściwość."""
        sekcja = self.dane_surowe.get("bank_csv")
        return None if sekcja is None else dict(sekcja)

    @property
    def firma_nazwa(self) -> str:
        """Pełna nazwa podmiotu — `Podmiot1/OsobaNiefizyczna/PelnaNazwa`
        w JPK_V7M spółki (schema: `TIdentyfikatorOsobyNiefizycznej`,
        `xsd:token` o długości 1–240).

        Dla spółki ta jedna wartość zastępuje trzy pola osoby fizycznej
        (imię, nazwisko, data urodzenia) — i dlatego ma tu własną
        właściwość z odmową, a nie surowy odczyt jak `firma_nip`. Pusta
        nazwa nie jest brakiem kosmetycznym: `PelnaNazwa` o zerowej
        długości łamie `minLength` schemy, więc program wypuściłby plik,
        który bramka odrzuci — a odrzucona deklaracja jest traktowana jak
        niezłożona.

        `[firma] nazwa` jest wypełniana przy zakładaniu podmiotu
        (`uslugi.inicjacja.zaloz_podmiot` odmawia pustej nazwy), więc
        odmowa niżej dotyczy pliku pisanego ręcznie albo wyczyszczonego
        po fakcie."""
        wartosc: str = self.dane_surowe.get("firma", {}).get("nazwa", "")
        if not wartosc.strip():
            raise KonfiguracjaError(
                "config.toml [firma] nazwa nie jest ustawiona. Wymagana w "
                "JPK_V7M podmiotu niebędącego osobą fizyczną "
                "(Podmiot1/OsobaNiefizyczna/PelnaNazwa) — wpisz nazwę "
                "dokładnie w brzmieniu z KRS, razem z formą prawną.", kod="konfiguracja.firma_nazwa"
            )
        return wartosc

    @property
    def spolka_email(self) -> str:
        """Adres e-mail spółki — `Podmiot1/OsobaNiefizyczna/Email`,
        element OBOWIĄZKOWY w `TPodmiotDowolnyBezAdresu` JPK_V7M.

        Osobne pole od `[podatnik] email`, a nie wspólne `[firma] email`,
        z tego samego powodu, dla którego spółka nie dostaje sekcji
        `[podatnik]`: to są dane KONTAKTOWE PODMIOTU SKŁADAJĄCEGO, a
        podmiotem składającym jest raz osoba fizyczna, raz spółka. Jedno
        pole dla obu form kusiłoby, żeby wypełnić je adresem właściciela w
        deklaracji spółki — czyli podać urzędowi kontakt do kogoś innego
        niż podatnik."""
        wartosc: str = self.dane_surowe.get("spolka", {}).get("email", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [spolka] email nie jest ustawiony. Wymagany w "
                "JPK_V7M (Podmiot1/OsobaNiefizyczna/Email) — wpisz adres "
                "kontaktowy SPÓŁKI, nie prywatny adres wspólnika: to on "
                "trafia do urzędu razem z deklaracją.", kod="konfiguracja.spolka_email"
            )
        return wartosc

    @property
    def forma_prawna(self) -> str:
        """Forma prawna podmiotu — jedna z `FORMY_PRAWNE`: `"jdg"`, `"sp_zoo"` albo `"sp_cywilna"`.

        BEZ WARTOŚCI DOMYŚLNEJ, i to jest cała treść tej właściwości.
        Forma prawna nie jest ustawieniem, które się zmienia — jest
        tożsamością podmiotu, ustaloną w chwili jego powstania i
        niezmienną przez całe życie bazy, dokładnie tak jak `entity_id`
        (`migrations/0016`, `CHECK (id = 1)`). Domyślnik zamieniłby ją w
        ZAŁOŻENIE, a repozytorium ma już zapisane, dlaczego to jest zły
        pomysł: `migrations/0026` odmawia `DEFAULT 'liniowy'` dla formy
        opodatkowania, bo „profil bez potwierdzonej formy ma być
        NIEZAŁOŻONY, a nie założony z domysłem". Argument obowiązuje tu o
        poziom wyżej i jest SILNIEJSZY: formy opodatkowania da się zmienić
        deklaracją, formy prawnej nie da się w ogóle — nowa forma prawna
        to nowy podmiot, nowa baza, nowy wpis w rejestrze.

        Konfiguracja sprzed tego pola dostaje odmowę z instrukcją, nie
        cichy `"jdg"`: podmiot właściciela jest JDG, ale program nie ma
        prawa wywnioskować tego z tego, że jest pierwszy."""
        wartosc: str = self.dane_surowe.get("firma", {}).get("forma_prawna", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [firma] forma_prawna nie jest ustawiona. "
                "Program nie zgaduje formy prawnej podmiotu — od niej zależy, "
                "czy podmiot prowadzi KPiR (osoba fizyczna) czy pełne księgi "
                "rachunkowe (spółka), a to nie jest różnica, którą da się "
                "poprawić po fakcie.\n"
                f"CO ZROBIĆ: wpisz w [firma] jedną z wartości: "
                f"{', '.join(FORMY_PRAWNE)}.", kod="konfiguracja.forma_prawna_brak"
            )
        if wartosc not in FORMY_PRAWNE:
            raise KonfiguracjaError(
                f"config.toml [firma] forma_prawna={wartosc!r} nieznana — "
                f"dozwolone: {', '.join(repr(f) for f in FORMY_PRAWNE)}.", kod="konfiguracja.forma_prawna_nieznana"
            )
        return wartosc

    @property
    def rodzaj_ksiegi(self) -> str:
        """Jaką księgę prowadzi ten podmiot: `"kpir"` albo
        `"ksiegi_handlowe"`.

        Odpowiedź na pytanie, którego program do tej pory nie umiał zadać,
        bo znał tylko jedną odpowiedź. Wyprowadzona z
        `forma_prawna` przez `RODZAJ_KSIEGI`, więc odmawia dokładnie tam,
        gdzie odmawia forma prawna — podmiot bez potwierdzonej formy nie ma
        rozpoznawalnej księgi i nie wolno mu przypisać żadnej."""
        return RODZAJ_KSIEGI[self.forma_prawna]

    @property
    def spolka_krs(self) -> str:
        """Numer KRS spółki. Zwraca `KonfiguracjaError`, dopóki
        config.toml [spolka] krs jest puste — identyfikator nadany przez
        sąd rejestrowy, którego program nie zgaduje tak samo, jak nie
        zgaduje NIP-u."""
        wartosc: str = self.dane_surowe.get("spolka", {}).get("krs", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [spolka] krs nie jest ustawiony. Numer KRS "
                "nadaje sąd rejestrowy przy wpisie spółki — przepisz go z "
                "postanowienia o wpisie albo z wydruku z ekrs.ms.gov.pl.", kod="konfiguracja.spolka_krs"
            )
        return wartosc

    @property
    def spolka_kapital_zakladowy(self) -> str:
        """Wysokość kapitału zakładowego spółki, jako napis (tak samo jak
        `kwota_przychodu_2024` — wartość przepisywana z dokumentu, nie
        liczona). Zwraca `KonfiguracjaError`, dopóki config.toml [spolka]
        kapital_zakladowy jest puste: kapitał zakładowy jest pierwszą
        pozycją bilansu otwarcia spółki, a zgadnięty byłby błędem
        merytorycznym od pierwszego dekretu."""
        wartosc: str = self.dane_surowe.get("spolka", {}).get(
            "kapital_zakladowy", ""
        )
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [spolka] kapital_zakladowy nie jest ustawiony. "
                "Kapitał zakładowy z umowy spółki jest pierwszą pozycją "
                "bilansu otwarcia — uzupełnij go przed pierwszym dekretem.", kod="konfiguracja.spolka_kapital_zakladowy"
            )
        return wartosc

    @property
    def firma_adres(self) -> str:
        """Adres siedziby własnej firmy — używany w JPK_PKPiR (K_5B) dla
        wierszy KPIR BEZ kontrahenta (remanent, odpis amortyzacyjny,
        koszty badawczo-rozwojowe): 
        — przy tych zdarzeniach podmiotem
        jest sam podatnik, więc pole opisuje rzeczywistość, nie fikcję.
        Zwraca `KonfiguracjaError`, dopóki config.toml [firma] adres jest
        puste — program nie zgaduje adresu siedziby."""
        wartosc: str = self.dane_surowe.get("firma", {}).get("adres", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [firma] adres nie jest ustawiony. Wymagany w "
                "JPK_PKPiR (K_5B) dla wierszy księgi bez kontrahenta "
                "(remanent, odpis amortyzacyjny, koszty B+R) — uzupełnij "
                "adres siedziby działalności przed wygenerowaniem JPK_PKPiR.", kod="konfiguracja.firma_adres"
            )
        return wartosc

    @property
    def firma_osoba_odpowiedzialna(self) -> str:
        """Osoba odpowiedzialna za treść zapisów (art. 14 ust. 4 UoR), używana jako D_9
        w JPK_KR_PD dla dekretów bez własnej osoby (zaksięgowanych przed migracją 0182).
        Dekret z osobą niesie ją sam (`dekret.osoba_odpowiedzialna`), więc nowe dekrety
        tej wartości nie czytają. Po obcięciu spacji niepusta i co najwyżej 256 znaków
        (TZnakowyJPK)."""
        wartosc = str(self.dane_surowe.get("firma", {}).get("osoba_odpowiedzialna", "")).strip()
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [firma] osoba_odpowiedzialna nie jest ustawiona, a w okresie jest dekret bez osoby "
                "(sprzed migracji 0182). Jego D_9 w JPK_KR_PD wymaga tej wartości: wpisz osobę odpowiedzialną za te zapisy.",
                kod="konfiguracja.firma_osoba_odpowiedzialna",
            )
        if len(wartosc) > 256:
            raise KonfiguracjaError(
                "config.toml [firma] osoba_odpowiedzialna ma więcej niż 256 znaków.",
                kod="konfiguracja.firma_osoba_odpowiedzialna",
            )
        return wartosc

    @property
    def firma_siedziba(self) -> dict[str, str | None]:
        """Adres siedziby do Podmiot1/Adres/AdresPol w JPK_KR_PD, z kluczy
        `[firma] siedziba_*`. Brak któregoś wymaganego klucza to odmowa z
        listą WSZYSTKICH brakujących naraz. Program nie zgaduje adresu i nie
        wstawia wypełniacza. KodKraju schemat ustala jako stałe PL, więc
        klucza na to nie ma."""
        firma = self.dane_surowe.get("firma", {})
        wymagane = (
            "siedziba_wojewodztwo",
            "siedziba_powiat",
            "siedziba_gmina",
            "siedziba_miejscowosc",
            "siedziba_kod_pocztowy",
            "siedziba_nr_domu",
        )
        opcjonalne = ("siedziba_ulica", "siedziba_nr_lokalu")
        brak = [k for k in wymagane if not str(firma.get(k, "")).strip()]
        if brak:
            raise KonfiguracjaError(
                "config.toml [firma] nie ma adresu siedziby wymaganego w JPK_KR_PD: "
                + ", ".join(brak)
                + ". Uzupełnij wszystkie naraz; program nie zgaduje adresu.",
                kod="konfiguracja.firma_siedziba",
            )
        return {
            klucz.removeprefix("siedziba_"): (str(firma.get(klucz, "")).strip() or None)
            for klucz in (*wymagane, *opcjonalne)
        }

    @property
    def data_rozpoczecia(self) -> date:
        """Data rozpoczęcia działalności z config.toml [dzialalnosc]
        data_rozpoczecia — tomllib parsuje literał TOML `YYYY-MM-DD`
        wprost do `datetime.date`. Wyznacza miesiąc startowy do liczenia
        zaliczki PIT narastająco (podatki.deklaracja)."""
        # Brak sekcji [dzialalnosc] to ta sama odmowa co pusta data: surowy KeyError zrywałby komunikat dla właściciela.
        wartosc = self.dane_surowe.get("dzialalnosc", {}).get("data_rozpoczecia")
        # Wzór serwera zostawia datę pustą do uzupełnienia: pusta albo nie-data to odmowa, nie data domyślna.
        if isinstance(wartosc, date):
            return wartosc
        if isinstance(wartosc, str):
            try:
                return date.fromisoformat(wartosc.strip())
            except ValueError:
                pass
        raise KonfiguracjaError(
            "config.toml [dzialalnosc] data_rozpoczecia nie jest ustawiona albo nie jest datą RRRR-MM-DD. "
            "Wpisz datę rozpoczęcia działalności (z CEIDG albo KRS); program jej nie zgaduje.",
            kod="konfiguracja.data_rozpoczecia",
        )

    @property
    def pierwsza_sprzedaz_wystawiona(self) -> bool:
        """Klucz [dzialalnosc] pierwsza_sprzedaz_wystawiona: `true`, gdy faktury sprzedaży z numeracją
        sprzed programu już istnieją. Brak klucza to `false`. Inny typ (np. napis "true") odmawia, bo
        wtedy program nie wiedziałby, czy numeracja jest przed programem, a zgadywanie nie wchodzi w grę."""
        wartosc = self.dane_surowe["dzialalnosc"].get("pierwsza_sprzedaz_wystawiona", False)
        if not isinstance(wartosc, bool):
            raise KonfiguracjaError(
                "config.toml [dzialalnosc] pierwsza_sprzedaz_wystawiona musi być true albo false.",
                kod="konfiguracja.pierwsza_sprzedaz_wystawiona",
            )
        return wartosc

    @property
    def data_zakonczenia(self) -> date | None:
        """Dzień zakończenia działalności z config.toml [dzialalnosc]
        data_zakonczenia, albo `None`, gdy klucza nie ma: działalność trwa.
        Brak klucza nie jest błędem i nie zmienia istniejących baz; tylko
        klucz obecny wyłącza terminy po tym dniu i wymusza remanent na ten
        dzień. Data musi przypadać nie wcześniej niż rozpoczęcie działalności."""
        wartosc = self.dane_surowe.get("dzialalnosc", {}).get("data_zakonczenia")
        if wartosc is None:
            return None
        if not isinstance(wartosc, date):
            raise KonfiguracjaError(
                "config.toml [dzialalnosc] data_zakonczenia musi być datą TOML (RRRR-MM-DD).",
                kod="konfiguracja.data_zakonczenia",
            )
        if wartosc < self.data_rozpoczecia:
            raise KonfiguracjaError(
                "config.toml [dzialalnosc] data_zakonczenia wypada przed data_rozpoczecia.",
                kod="konfiguracja.data_zakonczenia",
            )
        return wartosc

    def sciezka(self, klucz: str) -> Path:
        """Zwraca ścieżkę z sekcji [sciezki] jako bezwzględną, wobec
        katalogu głównego repo.

        Wyjątek jest jeden: klucz `xsd` ma DOMYŚLNĄ wartość, gdy
        config.toml go nie zawiera — `SCHEMATY_XSD_DOMYSLNE`, katalog
        spakowany WEWNĄTRZ pakietu. Pierwszeństwo jest
        jawne i w tej kolejności: **wpis w config.toml, jeśli obecny,
        ZAWSZE wygrywa** nad wartością domyślną — właściciel musi mieć
        jak podstawić nowszy schemat od Ministerstwa Finansów, bez
        czekania na nową wersję programu. Brak wpisu -> spakowany
        katalog; wpis obecny -> ten wskazany. Każdy INNY klucz niż `xsd`
        zachowuje się dokładnie jak dotąd: brak wpisu (albo brak całej
        sekcji `[sciezki]`) to `KeyError` — dla tamtych kluczy nie ma
        sensownej wartości domyślnej (`baza_danych` bez wpisu nie ma
        gdzie wskazywać)."""
        if klucz == "xsd" and "xsd" not in self.dane_surowe.get("sciezki", {}):
            return SCHEMATY_XSD_DOMYSLNE
        wzgledna: str = self.dane_surowe["sciezki"][klucz]
        return self.katalog_glowny / wzgledna

    @property
    def katalog_zalacznikow(self) -> Path:
        """`dane/zalaczniki/` — obok pliku bazy z `[sciezki] baza_danych`
        (na serwerze `/var/lib/eliczydlo/dane/zalaczniki/`), bez osobnego
        klucza w config.toml. Tu leżą KOPIE plików przyjętych przez
        `uslugi.dokumenty.zarejestruj_kopie`; poza gitem (reguła twarda 1
        README), w kopii zapasowej razem ze zrzutem bazy."""
        return self.sciezka("baza_danych").parent / "zalaczniki"

    @property
    def sekrety_katalog_wspolny(self) -> Path:
        """Katalog z `[sekrety].katalog` BEZ segmentu podmiotu — wspólny
        dla wszystkich podmiotów, które wskazują to samo miejsce.

        Ścieżka WZGLĘDNA jest rozwijana wobec katalogu z `config.toml`,
        dokładnie jak wszystkie ścieżki danych w `sciezka` — dzięki
        temu drugi config w drugim katalogu ma automatycznie własne
        sekrety, tym samym mechanizmem, którym ma już własne `dane/`,
        `dane/eksport` i `20_BIEZACE`. Ścieżka BEZWZGLĘDNA (tak jest
        skonfigurowana instalacja właściciela: katalog domowy poza repo)
        zostaje bezwzględna i jest wtedy WSPÓLNA — stąd nazwa i stąd
        segment NIP-u w `sekrety_katalog` niżej.

        Ta właściwość służy do wskazania starego, płaskiego układu w
        komunikacie `core.sekrety` (plik wprost w katalogu wspólnym nie jest
        czytany), nie do czytania sekretów. Materiał czyta się przez
        `core.sekrety.sciezka_sekretu`."""
        katalog = self.dane_surowe.get("sekrety", {}).get("katalog")
        if not katalog:
            raise KonfiguracjaError(
                "config.toml nie ma wpisu `katalog` w sekcji [sekrety], więc program nie wie, gdzie leżą certyfikaty "
                "i hasła. Dopisz go według wzoru z config.toml w repozytorium.",
                kod="konfiguracja.sekrety_katalog",
            )
        surowa = Path(katalog)
        if surowa.is_absolute():
            return surowa
        return self.katalog_glowny / surowa

    @property
    def sekrety_katalog(self) -> Path:
        """Katalog sekretów TEGO podmiotu: `sekrety_katalog_wspolny` +
        segment NIP-u.

        Certyfikat KSeF jest wydawany NA NIP, a token e-US należy do
        konkretnego podatnika — nazwa kluczowana samym środowiskiem
        (`ksef-prod.p12`) daje dwóm podmiotom wskazującym ten sam katalog
        JEDEN plik. Skutek: faktura podmiotu A podpisana certyfikatem
        podmiotu B. Segment NIP-u rozdziela te przestrzenie nazw także
        wtedy, gdy `[sekrety].katalog` jest ścieżką bezwzględną i oba
        configi wskazują ją tak samo."""
        return self.sekrety_katalog_wspolny / self.firma_nip

    @property
    def ksef_srodowisko_domyslne(self) -> str:
        """Środowisko KSeF, na które idą operacje bez jawnego `--srodowisko`, z `config.toml [ksef]
        srodowisko_domyslne`. Brak klucza, brak sekcji albo pusty napis to odmowa z jego nazwą. Nazwy
        nie są tu zawężane do `test`/`prod`: zbiór środowisk daje `[ksef.srodowiska]`."""
        ksef = self.dane_surowe.get("ksef", {})
        srodowisko = ksef.get("srodowisko_domyslne") if isinstance(ksef, dict) else None
        if not isinstance(srodowisko, str) or not srodowisko.strip():
            raise KonfiguracjaError(
                "config.toml [ksef] srodowisko_domyslne nie jest ustawiony. Wpisz nazwę środowiska "
                "z [ksef.srodowiska], np. \"test\": program nie zgaduje, na które środowisko KSeF pójdzie wysyłka.",
                kod="konfiguracja.ksef_srodowisko_domyslne",
            )
        return srodowisko

    def ksef_base_url(self, srodowisko: str) -> str:
        base_url: str = self.dane_surowe["ksef"]["srodowiska"][srodowisko]["base_url"]
        return base_url

    @property
    def nip_pracodawcow(self) -> list[str]:
        """NIP-y obecnego i byłych pracodawców podatnika — art. 9a ust. 3
        ustawy o PIT (`core.stop_9a`). Pusta lista domyślnie (DO UZUPEŁNIENIA),
        patrz config.toml [podatki].

        Spółka z o.o. (tor ksiąg handlowych) nie ma pracodawcy: art. 9a ust. 3 PIT dotyczy
        podatnika PIT, a spółka płaci CIT. Jej lista jest zawsze pusta, więc wpis NIP-u nie
        wymusza potwierdzenia ani nie blokuje wystawienia. Spółka cywilna (tor KPiR, PIT wspólników)
        zostaje przy liście. Mapa `RODZAJ_KSIEGI` jest jedynym predykatem toru, bez `if` na formie.
        Brak formy w configu nie jest tu zgadywany: lista wraca taka, jaka jest w pliku."""
        forma = self.dane_surowe.get("firma", {}).get("forma_prawna", "")
        if RODZAJ_KSIEGI.get(forma) == "ksiegi_handlowe":
            return []
        wartosc = self.dane_surowe.get("podatki", {}).get("nip_pracodawcow", [])
        if not isinstance(wartosc, list):
            raise KonfiguracjaError(
                'config.toml [podatki] nip_pracodawcow ma być listą NIP-ów w cudzysłowie, np. ["1234563218"]. '
                "Sam napis albo liczba nie są listą NIP-ów.",
                kod="konfiguracja.nip_pracodawcow_format",
            )
        zle = [wpis for wpis in wartosc if not _nip_pracodawcy_poprawny(wpis)]
        if zle:
            raise KonfiguracjaError(
                'config.toml [podatki] nip_pracodawcow: każdy wpis ma mieć 10 cyfr, np. ["1234563218"]. '
                f"Pierwszy błędny wpis: {zle[0]!r}.",
                kod="konfiguracja.nip_pracodawcow_format",
            )
        return list(wartosc)

    @property
    def brak_pracodawcow(self) -> bool:
        """Jawna deklaracja `[podatki] brak_pracodawcow = true`: podatnik nigdy nie miał pracodawcy.
        Pusta lista `nip_pracodawcow` tego nie mówi, bo znaczy też „nie wpisano”, a program nie zgaduje,
        które z tego jest prawdą. Deklaracja razem z wpisanym NIP-em się wyklucza i odmawia."""
        wartosc = self.dane_surowe.get("podatki", {}).get("brak_pracodawcow", False)
        if not isinstance(wartosc, bool):
            raise KonfiguracjaError(
                "config.toml [podatki] brak_pracodawcow ma być true albo false.",
                kod="konfiguracja.brak_pracodawcow_format",
            )
        if wartosc and self.nip_pracodawcow:
            raise KonfiguracjaError(
                "config.toml [podatki] brak_pracodawcow = true, a nip_pracodawcow ma wpisy. Te dwie rzeczy "
                "się wykluczają: usuń jedną z nich.",
                kod="konfiguracja.brak_pracodawcow_sprzeczne",
            )
        return wartosc

    @property
    def zus_rachunek_skladkowy(self) -> str:
        """Numer rachunku składkowego (NRS) płatnika w ZUS — jeden rachunek
        na wszystkie składki (społeczne, zdrowotną, FP, FGŚP, FS i FEP),
        nadany przez ZUS indywidualnie. ZUS nie publikuje wzoru numeru,
        więc program go TYLKO CZYTA i przepuszcza dalej w postaci wpisanej
        (walidację formatu i sumy kontrolnej robi `podatki.przelew_qr
        .normalizuj_rachunek` przed włożeniem do kodu QR). Zwraca
        `KonfiguracjaError`, dopóki pole config.toml [zus]
        rachunek_skladkowy jest puste — czyta je dziś wyłącznie kod QR
        przelewu składki (`uslugi.przelew_qr`), więc odmowa dotyka tylko
        tej pozycji, a nie reszty programu; zgadnięty albo zepięty z
        mikrorachunku numer skierowałby przelew pod cudzy adres."""
        wartosc = self.dane_surowe.get("zus", {}).get("rachunek_skladkowy", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [zus] rachunek_skladkowy nie jest ustawiony. "
                "Numer rachunku składkowego (NRS) nadaje ZUS indywidualnie "
                "— przepisz go z decyzji ZUS albo z PUE/eZUS (kartoteka "
                "płatnika) do config.toml, przed wygenerowaniem kodu QR "
                "przelewu składki.", kod="konfiguracja.zus_rachunek_skladkowy"
            )
        return str(wartosc).strip()

    @property
    def kod_urzedu_skarbowego(self) -> str:
        """Kod właściwego urzędu skarbowego (`kus:TKodUS` w schemie
        JPK_V7M) — element `Naglowek/KodUrzedu`, wymagany w KAŻDYM JPK_V7M
        Zwraca `KonfiguracjaError`, dopóki pole
        config.toml [jpk] kod_urzedu_skarbowego jest puste — zgadnięty kod
        byłby błędem merytorycznym tej samej klasy co sztywne P_18A z
         urząd zależy od adresu siedziby
        podatnika, którego program nie zna, i nie wolno mu zgadywać."""
        wartosc: str = self.dane_surowe.get("jpk", {}).get("kod_urzedu_skarbowego", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [jpk] kod_urzedu_skarbowego nie jest ustawiony. "
                "Znajdź właściwy kod urzędu skarbowego (wg adresu siedziby "
                "działalności) na podatki.gov.pl/urzedy-skarbowe/ i wpisz go "
                "przed pierwszym wygenerowaniem JPK_V7M.", kod="konfiguracja.kod_urzedu_skarbowego"
            )
        return wartosc

    @property
    def jpk_srodowisko_domyslne(self) -> str:
        """Bramka JPK, na którą idzie wysyłka bez jawnego `--srodowisko`: `test`
        albo `prod`, z `config.toml [jpk] srodowisko_domyslne`. Osobny klucz od
        `[ksef]`: bramka e-Dokumenty MF to nie KSeF, a JPK nie dziedziczy środowiska
        KSeF. Brak klucza to odmowa z jego nazwą; program nie zgaduje bramki, na którą
        idzie deklaracja."""
        wartosc: str = self.dane_surowe.get("jpk", {}).get("srodowisko_domyslne", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [jpk] srodowisko_domyslne nie jest ustawiony. Wpisz \"test\" "
                "albo \"prod\": na tę bramkę MF pójdzie wysyłka JPK_V7M bez jawnego "
                "--srodowisko.", kod="konfiguracja.jpk_srodowisko_domyslne"
            )
        if wartosc not in ("test", "prod"):
            raise KonfiguracjaError(
                f"config.toml [jpk] srodowisko_domyslne = {wartosc!r}: dozwolone test, prod.",
                kod="konfiguracja.jpk_srodowisko_domyslne",
            )
        return wartosc

    def _odmowa_podatnik(self, pole: str) -> KonfiguracjaError:
        """Wspólny komunikat dla pól sekcji `[podatnik]`.

        Sekcji `[podatnik]` NIE MA w `config.toml` spółki i nie jest to
        brak do uzupełnienia — spółka nie ma imienia ani daty urodzenia.
        `dane_surowe["podatnik"]["imie"]` na podmiocie bez tej sekcji dałoby
        goły `KeyError: 'podatnik'` — ślad stosu zamiast zdania, więc ta
        ścieżka musi mówić, co się właściwie stało."""
        czyja_forma = self.dane_surowe.get("firma", {}).get("forma_prawna", "")
        if czyja_forma and czyja_forma != "jdg":
            return KonfiguracjaError(
                f"config.toml nie ma [podatnik] {pole}, bo podmiot ma "
                f"forma_prawna = {czyja_forma!r} — a sekcja [podatnik] opisuje "
                "OSOBĘ FIZYCZNĄ prowadzącą działalność.\n"
                "JPK_V7M takiego podmiotu program buduje z nagłówkiem "
                "Podmiot1/OsobaNiefizyczna (pełna nazwa zamiast imienia i "
                "daty urodzenia), czyli z [firma] nazwa i [spolka] email — "
                "jeżeli widzisz ten komunikat przy generowaniu JPK_V7M, to "
                "znaczy, że pyta o niego kod, który jeszcze nie rozróżnia "
                "formy prawnej.\n"
                "JPK_PKPiR i JPK_ST wciąż mają w tym programie wyłącznie "
                "nagłówek osoby fizycznej — "
                "złóż je poza programem albo poczekaj na rozgałęzienie tych "
                "dwóch generatorów."
            )
        return KonfiguracjaError(
            f"config.toml [podatnik] {pole} nie jest ustawione. Wymagane w "
            "JPK_V7M (Podmiot1/OsobaFizyczna) — uzupełnij przed pierwszym "
            "wygenerowaniem JPK."
        )

    @property
    def podatnik_imie(self) -> str:
        """Odmowa przy braku klucza albo pustym imieniu: wzór serwera zostawia imię do
        uzupełnienia, a JPK_V7M z pustym imieniem nie ma powstać. Imię jest czytane przed
        datą urodzenia; kolejność zgłaszania przy kilku brakach ustala `jpk/v7m.py` (`test_gui_vat_jpk.py`).
        Dotyczy też configu BEZ sekcji `[podatnik]` (komunikat dla spółki)."""
        sekcja = self.dane_surowe.get("podatnik")
        if sekcja is None or "imie" not in sekcja or not str(sekcja["imie"]).strip():
            raise self._odmowa_podatnik("imie")
        imie: str = sekcja["imie"]
        return imie

    @property
    def podatnik_nazwisko(self) -> str:
        """Odmowa przy braku klucza — reszta jak w `podatnik_imie`."""
        sekcja = self.dane_surowe.get("podatnik")
        if sekcja is None or "nazwisko" not in sekcja or not str(sekcja["nazwisko"]).strip():
            raise self._odmowa_podatnik("nazwisko")
        nazwisko: str = sekcja["nazwisko"]
        return nazwisko

    @property
    def podatnik_data_urodzenia(self) -> date:
        """Data urodzenia podatnika — wymagana w `Podmiot1/OsobaFizyczna`
        JPK_V7M (schema: `etd:TIdentyfikatorOsobyFizycznej2`). Zwraca
        `KonfiguracjaError` dopóki config.toml [podatnik] data_urodzenia
        jest puste — dana osobowa, której program nie zgaduje."""
        wartosc: date | None = self.dane_surowe.get("podatnik", {}).get("data_urodzenia")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [podatnik] data_urodzenia nie jest ustawiona. "
                "Wymagana w JPK_V7M (Podmiot1/OsobaFizyczna/DataUrodzenia) — "
                "uzupełnij przed pierwszym wygenerowaniem JPK_V7M.", kod="konfiguracja.podatnik_data_urodzenia"
            )
        # Parser TOML daje `date` dla daty niecytowanej i napis dla
        # zacytowanej; obie formy mają dawać tę samą wartość, więc napis
        # jest normalizowany TUTAJ, a nie osobno u każdego konsumenta
        # (`jpk.v7m` duck-typing, `jpk.metadane` dane autoryzujące).
        if isinstance(wartosc, str):
            try:
                return date.fromisoformat(wartosc.strip())
            except ValueError as exc:
                raise KonfiguracjaError(
                    "config.toml [podatnik] data_urodzenia ma napis, który nie "
                    "jest datą w postaci RRRR-MM-DD. Popraw wpis (data bez "
                    "cudzysłowów też jest poprawna); treści pola komunikat nie "
                    "przepisuje, bo to dana osobowa.",
                    kod="konfiguracja.podatnik_data_urodzenia",
                ) from exc
        return wartosc

    @property
    def podatnik_email(self) -> str:
        """Adres e-mail podatnika — wymagany w `Podmiot1/OsobaFizyczna`
        JPK_V7M (`Email`, pole obowiązkowe w `TPodmiotDowolnyBezAdresu`).
        Zwraca `KonfiguracjaError` dopóki config.toml [podatnik] email
        jest puste."""
        wartosc: str = self.dane_surowe.get("podatnik", {}).get("email", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [podatnik] email nie jest ustawiony. Wymagany w "
                "JPK_V7M (Podmiot1/OsobaFizyczna/Email) — uzupełnij przed "
                "pierwszym wygenerowaniem JPK_V7M.", kod="konfiguracja.podatnik_email"
            )
        return wartosc

    # --- adres zamieszkania podatnika (ścieżki i D) ---
    @property
    def podatnik_adres_zamieszkania(self) -> str:
        """Adres zamieszkania podatnika z config.toml [podatnik]
        adres_zamieszkania (działalność bez
        stałego miejsca, więc adres podatnika w PIT-36L i płatnika w DRA to
        adres zamieszkania). Wzór PIT-36L(21) nie ma pola adresu — adres
        stoi na wydruku kontrolnym zeznania, bo od niego zależy urząd
        (art. 45 ust. 1b ustawy o PIT: naczelnik właściwy według miejsca
        zamieszkania podatnika w dniu składania zeznania). Odmowa, dopóki
        pole jest puste albo go nie ma — program nie zgaduje adresu."""
        wartosc: str = self.dane_surowe.get("podatnik", {}).get("adres_zamieszkania", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [podatnik] adres_zamieszkania nie jest ustawiony. "
                "Wymagany przy zeznaniu PIT-36L (urząd właściwy według miejsca "
                "zamieszkania, art. 45 ust. 1b ustawy o PIT) i w DRA — wpisz "
                'adres, np. adres_zamieszkania = "ul. Przykładowa 1, 00-000 '
                'Miasto".', kod="konfiguracja.podatnik_adres_zamieszkania"
            )
        return wartosc

    def jpk_bramka_base_url(self, srodowisko: str) -> str:
        """Host usługi e-Dokumenty MF dla `srodowisko` (`test` albo `prod`),
        z `config.toml [jpk.bramka]`. To host bez ścieżki `/api` — ścieżki
        endpointów (`/api/Storage/...`) dokleja `eliczydlo.jpk.bramka`."""
        wartosc: str | None = (
            self.dane_surowe.get("jpk", {}).get("bramka", {}).get(f"base_url_{srodowisko}")
        )
        if not wartosc:
            raise KonfiguracjaError(
                f"config.toml [jpk.bramka] base_url_{srodowisko} nie jest ustawiony.", kod="konfiguracja.jpk_bramka_base_url"
            )
        if isinstance(wartosc, str) and urlsplit(wartosc).hostname in JPK_BRAMKA_STARE_HOSTY:
            # Stary host odmawia przed każdym krokiem sieciowym i przed wierszem próby (wołający
            # czytają adres tuż przed nimi). Podmiana po cichu zmieniłaby adres, pod który idzie
            # deklaracja, bez wiedzy właściciela.
            zalecenia = " i ".join(f'base_url_{s} = "{a}"' for s, a in JPK_BRAMKA_ADRESY.items())
            raise KonfiguracjaError(
                f'config.toml [jpk.bramka] base_url_{srodowisko} = "{wartosc}" to stary adres bramki '
                "e-Dokumenty MF z wydania 0.1.0. Program go nie podmienia i nie wysyła przez niego "
                "deklaracji.\n"
                f"CO ZROBIĆ: w [jpk.bramka] wpisz {zalecenia} (tak jak w szablonie nowego configu).",
                kod="konfiguracja.jpk_bramka_stary_adres",
            )
        return wartosc

    @property
    def status_vat_do_uzupelnienia(self) -> bool:
        """Czy właściciel nie podał jeszcze statusu VAT. Taki config zakłada program przy tworzeniu
        firmy: pusty napis zamiast zgadniętej wartości."""
        wartosc: object = self.dane_surowe.get("dzialalnosc", {}).get("status_vat")
        return wartosc == ""

    @property
    def status_vat(self) -> str:
        """Status VAT firmy NA DZIŚ (nie: decyzja docelowa) — czyta go
        ekran "VAT i JPK". Firma bez rejestracji VAT ma puste rejestry VAT
        dlatego, że VAT nie jest naliczany, NIE dlatego że brak sprzedaży.
        Program nie zgaduje daty rejestracji — wartość zmienia się w
        config.toml dopiero PO faktycznym złożeniu i przyjęciu VAT-R.
        `"niezarejestrowany"` domyślnie (bezpieczny: nie nalicza VAT bez
        rejestracji), jeśli pole nie jest ustawione w konfiguracji
        (minimalne konfiguracje testowe)."""
        wartosc: str = self.dane_surowe.get("dzialalnosc", {}).get(
            "status_vat", "niezarejestrowany"
        )
        if wartosc not in ("niezarejestrowany", "czynny"):
            raise KonfiguracjaError(
                f"config.toml [dzialalnosc] status_vat={wartosc!r} nieznany — "
                "dozwolone: 'niezarejestrowany', 'czynny'.", kod="konfiguracja.status_vat_nieznany"
            )
        return wartosc

    @property
    def kwota_przychodu_2024(self) -> str:
        """Kwota przychodu z zeznania PIT za 2024 — dane autoryzujące do
        bramki JPK_V7M. Zwraca `KonfiguracjaError`, dopóki pole
        config.toml [jpk] kwota_przychodu_2024 jest puste — błędna kwota
        (w tym domyślne 0) oznacza deklarację odrzuconą jak niezłożoną."""
        wartosc: str = self.dane_surowe.get("jpk", {}).get("kwota_przychodu_2024", "")
        if not wartosc:
            raise KonfiguracjaError(
                "config.toml [jpk] kwota_przychodu_2024 nie jest ustawiona. "
                "Sprawdź rzeczywisty przychód za 2024 r. w e-Urzędzie "
                "Skarbowym przed pierwszą wysyłką JPK — błędna kwota "
                "autoryzująca oznacza deklarację traktowaną jak niezłożoną.", kod="konfiguracja.kwota_przychodu_2024"
            )
        return wartosc

    def kwota_przychodu_za_rok(self, rok: int) -> str:
        """Kwota przychodu z zeznania PIT za `rok` z `[jpk] kwota_przychodu_{rok}`
        — dane autoryzujące bramek MF (JPK i e-Deklaracje mają to samo źródło:
        przychód z zeznania za rok składania minus 2). Dla 2024 to ten sam
        klucz co `kwota_przychodu_2024`. Brak albo puste pole to
        `KonfiguracjaError` z nazwą klucza, nigdy wartość domyślna."""
        klucz = f"kwota_przychodu_{rok}"
        wartosc = self.dane_surowe.get("jpk", {}).get(klucz, "")
        if not isinstance(wartosc, str):
            raise KonfiguracjaError(
                f'config.toml [jpk] {klucz} ma być napisem w cudzysłowie (np. "12345.67"), '
                "nie liczbą: kwota idzie do bramki dokładnie tak, jak ją przepisano.", kod="konfiguracja.kwota_przychodu_zly_format"
            )
        if not wartosc.strip():
            raise KonfiguracjaError(
                f"config.toml [jpk] {klucz} nie jest ustawiona. Przepisz przychód z "
                f"zeznania PIT za {rok} r. (e-Urząd Skarbowy) — błędna kwota autoryzująca "
                "oznacza dokument traktowany jak niezłożony.", kod="konfiguracja.kwota_przychodu_brak"
            )
        return wartosc

    @property
    def zus_producent_programu(self) -> str:
        """Producent programu w nagłówku KEDU deklaracji ZUS DRA
        (`naglowek.KEDU/program/producent`) — `[zus] producent_programu`
        z configu instancji.

        Plik KEDU mówi ZUS, jakim programem powstała deklaracja, więc
        instancja wysyła tu WŁASNĄ wartość (poprzednik eLiczydła wysyłał
        domenę swojej instancji, zanonimizowaną przy przenoszeniu kodu),
        a bez wpisu w configu idzie wartość projektu:
        `PRODUCENT_PROGRAMU_DOMYSLNY`, czyli domena `eliczydlo.pl` według
        `strona/CNAME` i `AGENTS.md` — nie placeholder `kowalski.example`,
        który został w kodzie po tej samej anonimizacji.

        Ograniczenia z schemy KEDU (`t_program_producent` w
        `kedu_5_7.xsd`): długość 1–64 znaków, a znaki muszą być
        zapisywalne w treści XML 1.0 (schemy nie mają wzorca, ale pole
        trafia do elementu tekstowego, więc znaki kontrolne poza
        tabulatorem i końcami linii złamałyby plik dopiero w generatorze).
        Odmowa przy odczycie configu, zanim generator zbuduje plik —
        bez cichego obcinania."""
        wartosc = self.dane_surowe.get("zus", {}).get("producent_programu")
        # Pusty string to świadomie ten sam przypadek co brak wpisu:
        # instancja bez zdania dostaje wartość projektu, nie odmowę.
        if wartosc is None or (isinstance(wartosc, str) and not wartosc.strip()):
            return PRODUCENT_PROGRAMU_DOMYSLNY
        if not isinstance(wartosc, str):
            raise KonfiguracjaError(
                "config.toml [zus] producent_programu ma być napisem w "
                "cudzysłowie (TOML bez cudzysłowu daje liczbę).",
                kod="konfiguracja.zus_producent_programu_typ",
            )
        producent = wartosc.strip()
        if len(producent) > PRODUCENT_PROGRAMU_LIMIT_ZNAKOW:
            raise KonfiguracjaError(
                f"config.toml [zus] producent_programu ma {len(producent)} znaków, "
                f"a pole `producent` nagłówka KEDU przyjmuje najwyżej "
                f"{PRODUCENT_PROGRAMU_LIMIT_ZNAKOW} (t_program_producent w "
                "kedu_5_7.xsd) — skróć wartość, bramka ZUS odrzuciłaby plik.",
                kod="konfiguracja.zus_producent_programu_dlugosc",
            )
        if not _znaki_xml_ok(producent):
            raise KonfiguracjaError(
                "config.toml [zus] producent_programu ma znak, którego nie "
                "wolno wpisać w treść XML 1.0 (np. znak kontrolny), a pole "
                "trafia do pliku KEDU.",
                kod="konfiguracja.zus_producent_programu_znaki",
            )
        return producent

    @property
    def zus_nazwa_skrocona_platnika(self) -> str:
        """Nazwa skrócona płatnika w DRA i RCA (`II.p6`, `t_NazwaSkrocona_31`):
        `[zus] nazwa_skrocona_platnika` z configu. Brak albo pusta wartość to
        odmowa: program nie zgaduje nazwy, a DRA bez niej nie przejdzie
        bramki ZUS. Limit 31 znaków z XSD."""
        wartosc = self.dane_surowe.get("zus", {}).get("nazwa_skrocona_platnika")
        if not isinstance(wartosc, str) or not wartosc.strip():
            raise KonfiguracjaError(
                "config.toml [zus] nazwa_skrocona_platnika nie jest ustawiona. "
                "Program nie zgaduje nazwy skróconej płatnika: wpisz ją w [zus], "
                "tak jak figuruje w ePłatniku.",
                kod="konfiguracja.zus_nazwa_skrocona_brak",
            )
        nazwa = wartosc.strip()
        if len(nazwa) > NAZWA_SKROCONA_LIMIT_ZNAKOW:
            raise KonfiguracjaError(
                f"config.toml [zus] nazwa_skrocona_platnika ma {len(nazwa)} znaków, "
                f"a limit schematu KEDU to {NAZWA_SKROCONA_LIMIT_ZNAKOW}.",
                kod="konfiguracja.zus_nazwa_skrocona_dlugosc",
            )
        if not _znaki_xml_ok(nazwa):
            raise KonfiguracjaError(
                "config.toml [zus] nazwa_skrocona_platnika zawiera znak, którego nie "
                "wolno wpisać do XML (np. < > & cudzysłów).",
                kod="konfiguracja.zus_nazwa_skrocona_znaki",
            )
        return nazwa

    @property
    def zus_platnik_pobiera_wynagrodzenie(self) -> bool:
        """Domyślna decyzja płatnika o wynagrodzeniu od zasiłków (DRA V.02): `[zus] platnik_pobiera_wynagrodzenie`,
        `true` albo `false`. Czytana tylko przy zasiłku wypłacanym przez płatnika (ponad 20 ubezpieczonych).
        Brak klucza albo wartość inna niż bool to odmowa: program nie zgaduje decyzji płatnika (reguła 5)."""
        wartosc = self.dane_surowe.get("zus", {}).get("platnik_pobiera_wynagrodzenie")
        if wartosc is None:
            raise KonfiguracjaError(
                "config.toml [zus] platnik_pobiera_wynagrodzenie nie jest ustawiony, a płatnik wypłaca zasiłek. "
                "Wpisz true albo false: wynagrodzenie płatnika (DRA V.02, 0,1 %) program nie zgaduje.",
                kod="konfiguracja.zus_pobiera_wynagrodzenie_brak",
            )
        if not isinstance(wartosc, bool):
            raise KonfiguracjaError(
                "config.toml [zus] platnik_pobiera_wynagrodzenie ma być true albo false (bez cudzysłowu).",
                kod="konfiguracja.zus_pobiera_wynagrodzenie_typ",
            )
        return wartosc

    @property
    def aktualizacja_sprawdzaj_przy_starcie(self) -> bool:
        """Czy przy starcie okna sprawdzać GitHub Releases o nową wersję.

        Wartość z config.toml `[aktualizacja] sprawdzaj_przy_starcie`,
        DOMYŚLNIE False: połączenie z GitHubem powstaje na polecenie
        użytkownika (`aktualizacja sprawdz`, przycisk okna i strony), a
        przy starcie wyłącznie wtedy, gdy sam je włączył. Klucz prawdziwy
        typu bool: napis "false" z cudzysłowem to w TOML napis, nie
        flaga, i cichy traktowanie go jako prawdy odwróciłoby sens
        przełącznika."""
        wartosc = self.dane_surowe.get("aktualizacja", {}).get(
            "sprawdzaj_przy_starcie", False
        )
        if not isinstance(wartosc, bool):
            raise KonfiguracjaError(
                "config.toml [aktualizacja] sprawdzaj_przy_starcie ma być "
                "prawdziwą flagą TOML (true albo false, bez cudzysłowu), "
                f"nie {wartosc!r}.", kod="konfiguracja.aktualizacja_przy_starcie"
            )
        return wartosc

    @property
    def prog_reguly_zakupu(self) -> int | None:
        """Po ilu identycznych decyzjach księgowania zakupu dla tego
        samego NIP sprzedawcy program MOŻE zaproponować zapisanie reguły
        (`kpir.reguly.propozycje`), z `config.toml [kpir] prog_reguly_
        zakupu`.

        Bez klucza w configu zwraca `None` i propozycji nie ma NIGDY —
        to świadomy brak domyślnej wartości, nie luka: licznik bez progu
        musiałby sam rozstrzygnąć, po której decyzji użytkownik „już
        zdecydował", czyli zgadywać. Użytkownik włącza podpowiedzi
        własną liczbą (przykład w config.toml), a reguła i tak wchodzi
        dopiero po jego zatwierdzeniu. Wartość ma być całkowitą dodatnią
        flagą TOML; napis w cudzysłowie i flaga prawda/fałsz są odmawiane
        na odczycie configu, zanim cokolwiek policzy licznik."""
        wartosc = self.dane_surowe.get("kpir", {}).get("prog_reguly_zakupu")
        if wartosc is None:
            return None
        if isinstance(wartosc, bool) or not isinstance(wartosc, int):
            raise KonfiguracjaError(
                "config.toml [kpir] prog_reguly_zakupu ma być liczbą "
                "całkowitą bez cudzysłowu (np. 3), nie napisem ani flagą "
                f"true/false — jest: {wartosc!r}.",
                kod="konfiguracja.prog_reguly_zakupu_typ",
            )
        if wartosc < 1:
            raise KonfiguracjaError(
                "config.toml [kpir] prog_reguly_zakupu ma być liczbą "
                f"dodatnią (przynajmniej 1), a jest: {wartosc}.",
                kod="konfiguracja.prog_reguly_zakupu_wartosc",
            )
        return wartosc


def ucieczka_toml(wartosc: str) -> str:
    """Treść napisu TOML do wstawienia między cudzysłowy: odwrotny ukośnik
    i cudzysłów dostają ucieczkę. Znaku nowej linii ta funkcja nie zmienia —
    napis z nową linią nie jest poprawnym napisem podstawowym TOML, więc
    wołający sprawdza gotowy tekst `tomllib` przed zapisem."""
    return wartosc.replace("\\", "\\\\").replace('"', '\\"')


def katalog_i_plik_configu(
    katalog_glowny: Path | None = None,
    *,
    sciezka_config: Path | str | None = None,
) -> tuple[Path, Path]:
    """Katalog główny i plik `config.toml`, które `wczytaj` wziąłby z tych argumentów.

    Kolejność pierwszeństwa jest opisana w `wczytaj`. Sama funkcja nie czyta pliku,
    więc pozwala ustalić, który plik był w grze, także wtedy, gdy wczytanie już odmówiło.
    """
    if sciezka_config is not None:
        sciezka = Path(sciezka_config)
        if not sciezka.is_file():
            raise KonfiguracjaError(f"--config wskazuje na nieistniejący plik: {sciezka}", kod="konfiguracja.plik_config_nie_istnieje")
        return sciezka.parent, sciezka
    if katalog_glowny is not None:
        return katalog_glowny, katalog_glowny / "config.toml"
    if ZMIENNA_SRODOWISKOWA_CONFIG in os.environ:
        sciezka = Path(os.environ[ZMIENNA_SRODOWISKOWA_CONFIG])
        if not sciezka.is_file():
            raise KonfiguracjaError(
                f"Zmienna {ZMIENNA_SRODOWISKOWA_CONFIG} wskazuje na "
                f"nieistniejący plik: {sciezka}", kod="konfiguracja.plik_config_nie_istnieje"
            )
        return sciezka.parent, sciezka
    root = znajdz_katalog_glowny()
    return root, root / "config.toml"


def wczytaj(
    katalog_glowny: Path | None = None,
    *,
    sciezka_config: Path | str | None = None,
) -> Konfiguracja:
    """Ładuje `config.toml`.

    KOLEJNOŚĆ PIERWSZEŃSTWA źródła (izolowany
    katalog testowy i tak trafił w prawdziwe repo, bo szukanie w górę
    od lokalizacji pakietu zawsze je znajdowało — jawne wskazanie musi
    wygrywać, nie może być tak, że jedyną barierą między testem a
    produkcją jest to, gdzie ktoś akurat postawił katalog):

    1. `sciezka_config` — jawna ścieżka DO PLIKU `config.toml`. Tego
       używa `--config` w CLI (`eliczydlo/__main__.py`).
    2. `katalog_glowny` — jawna ścieżka do KATALOGU zawierającego
       `config.toml`. Dotychczasowe API tej funkcji, używane w testach.
    3. zmienna środowiskowa `ELICZYDLO_CONFIG` (`ZMIENNA_SRODOWISKOWA_CONFIG`)
       — jawna ścieżka do pliku `config.toml`, ustawiana POZA kodem
       (np. w zadaniu Harmonogramu Windows).
    4. szukanie w górę od lokalizacji zainstalowanego pakietu —
       DOTYCHCZASOWE, NIEJAWNE zachowanie sprzed poprawki. Zostaje jako
       ostatni, najmniej pewny wariant (wygodny do jednorazowych
       uruchomień z repo), ale każdy jawny sposób powyżej go przebija.
    """
    root, sciezka = katalog_i_plik_configu(katalog_glowny, sciezka_config=sciezka_config)

    # Brak prawa odczytu (PermissionError) to też odmowa z nazwą pliku, nie surowy OSError z `open`.
    try:
        f = sciezka.open("rb")
    except OSError as exc:
        raise KonfiguracjaError(
            f"Nie da się odczytać {sciezka}: {exc.strerror or exc}. "
            "Sprawdź prawo odczytu do tego pliku i uruchom program ponownie.",
            kod="konfiguracja.nieczytelny",
        ) from exc
    with f:
        try:
            dane = tomllib.loads(f.read().decode("utf-8-sig"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            # Błąd składni w pliku, który użytkownik sam edytował (cudzysłów, brakujący
            # nawias): to odmowa z komunikatem o pliku, nie nieoczekiwany wyjątek.
            raise KonfiguracjaError(
                f"Nie da się odczytać {sciezka}: plik nie jest poprawnym TOML ({exc}). "
                "Popraw go w tym miejscu i uruchom program ponownie.",
                kod="konfiguracja.zly_toml",
            ) from exc
    sprawdz_wymagane_sekcje(dane, sciezka)
    return Konfiguracja(katalog_glowny=root, dane_surowe=dane, sciezka_config=sciezka)


_PRZYKLAD_NIP = 'nip = "1122003017"'


def sprawdz_wymagane_sekcje(dane: dict[str, Any], sciezka: Path) -> None:
    """Odmowa, gdy w treści brakuje sekcji albo klucza, bez których program nie wystartuje. `sciezka` to
    nazwa pliku w komunikacie. Zapis configu sprawdza tą funkcją nową treść PRZED podmianą pliku.

    Klucze, bez których każdy start padał dotąd na `KeyError` albo na złym typie w środku
    otwierania bazy, a ekran pokazywał to jako awarię bazy. Odmowa tutaj nazywa klucz i plik.
    Wszystkie odmowy są przed resztką startu, a wzór `uslugi.inicjacja.SZABLON_CONFIG` ma
    każdy z tych kluczy, więc zakładany podmiot nie zostaje odrzucony.
    """
    sciezki = dane.get("sciezki")
    if not isinstance(sciezki, dict):
        raise KonfiguracjaError(
            f"Plik {sciezka} nie ma sekcji [sciezki]. Bez niej program nie wie, "
            "gdzie leży baza: dopisz sekcję [sciezki] z kluczem baza_danych.",
            kod="konfiguracja.brak_sciezek",
        )
    baza = sciezki.get("baza_danych")
    if not isinstance(baza, str) or not baza.strip():
        raise KonfiguracjaError(
            f"Plik {sciezka} nie ma w [sciezki] klucza baza_danych z niepustą ścieżką w cudzysłowie, "
            'np. baza_danych = "dane/eliczydlo.db". Bez niego program nie wie, gdzie leży baza.',
            kod="konfiguracja.brak_baza_danych",
        )
    firma = dane.get("firma")
    if not isinstance(firma, dict) or "nip" not in firma:
        raise KonfiguracjaError(
            f"Plik {sciezka} nie ma klucza [firma] nip. Bez niego program nie wie, "
            f"czyją firmę otworzyć. NIP wpisuje się w cudzysłowie, np. {_PRZYKLAD_NIP}.",
            kod="konfiguracja.brak_nip",
        )
    nip = firma["nip"]
    if not isinstance(nip, str):
        raise KonfiguracjaError(
            f"Plik {sciezka}: [firma] nip = {nip!r} nie jest napisem. "
            f"NIP wpisuje się w cudzysłowie, np. {_PRZYKLAD_NIP}.",
            kod="konfiguracja.zly_nip",
        )
    if not nip.strip():
        raise KonfiguracjaError(
            f"Plik {sciezka}: [firma] nip jest pusty. "
            f"NIP wpisuje się w cudzysłowie, np. {_PRZYKLAD_NIP}.",
            kod="konfiguracja.brak_nip",
        )


#: Podkatalog katalogu kopii, do którego trafia ścieżka z configu serwera,
#: gdy nie wolno jej zostawić (bezwzględna, z dyskiem, z `..`).
PODKATALOG_SCIEZEK_SERWERA = "serwer"


def _czy_sciezka_wewnatrz(wartosc: object) -> bool:
    """Prawda, gdy `wartosc` to niepusta ścieżka WZGLĘDNA bez `..`, w obu
    zapisach naraz (uniksowym i windowsowym): ścieżka serwera, którą okno
    na Windows złożyłoby z katalogiem kopii w plik spoza niego (`/var/lib/x`
    daje `C:\\var\\lib\\x`, `..\\..\\x` wychodzi z katalogu)."""
    if not isinstance(wartosc, str) or not wartosc.strip():
        return False
    for sciezka in (PurePosixPath(wartosc), PureWindowsPath(wartosc)):
        if sciezka.is_absolute() or sciezka.drive or sciezka.root:
            return False
        if ".." in sciezka.parts:
            return False
    return True


def _bezpieczna_sciezka(wartosc: object, klucz: str) -> str:
    if _czy_sciezka_wewnatrz(wartosc):
        assert isinstance(wartosc, str)
        return wartosc
    return f"{PODKATALOG_SCIEZEK_SERWERA}/{klucz}"


def wczytaj_config_serwera_do_odczytu(
    tresc: str, *, katalog: Path, plik_config: Path, plik_bazy: str
) -> Konfiguracja:
    """Config podmiotu przysłany z serwera, wczytany na laptopie tylko do
    odczytu kopii.

    Nie woła `wczytaj`, więc nie wymaga `[sciezki] baza_danych` z configu serwera: ta ścieżka
    i tak jest podmieniana na plik kopii. Sprawdza tylko `[firma] nip`. Nie sprawdza ani systemu,
    ani `[sekrety] zrodlo`, ani `[harmonogram] system`; to robią dopiero wołający konkretnych funkcji.

    Ścieżki serwera nie mogą zostać: złożone z katalogiem na Windows (`/var/lib/...` daje
    `C:\\var\\lib\\...`) prowadziłyby okno do plików laptopa, więc tu każda ścieżka lokalna configu:

    - `[sciezki] baza_danych` to plik kopii (`plik_bazy`), zawsze;
    - `[sciezki] xsd` jest pomijany (schemy bierze pakiet);
    - pozostałe ścieżki zostają, tylko gdy są względne i bez `..`, inaczej
      trafiają do `serwer/<klucz>` pod `katalog`;
    - `[backup] rclone_exe` jest usuwany: okno nie uruchamia programów
      wskazanych przez serwer.

    `katalog` to katalog główny wynikowej konfiguracji (obok kopii),
    `plik_config` ścieżka zapisanego configu serwera."""
    try:
        dane = tomllib.loads(tresc)
    except tomllib.TOMLDecodeError as exc:
        raise KonfiguracjaError(f"Config serwera nie jest poprawnym TOML: {exc}", kod="konfiguracja.serwer_zly_toml") from exc
    firma = dane.get("firma")
    if not isinstance(firma, dict) or not isinstance(firma.get("nip"), str):
        raise KonfiguracjaError("Config serwera nie ma [firma] nip.", kod="konfiguracja.serwer_brak_nip")
    sciezki = dane.get("sciezki")
    sciezki = sciezki if isinstance(sciezki, dict) else {}
    wynik: dict[str, Any] = {
        klucz: _bezpieczna_sciezka(wartosc, klucz)
        for klucz, wartosc in sciezki.items()
        if klucz != "xsd"
    }
    wynik["baza_danych"] = plik_bazy
    dane["sciezki"] = wynik
    sekrety = dane.get("sekrety")
    if isinstance(sekrety, dict) and "katalog" in sekrety:
        sekrety["katalog"] = _bezpieczna_sciezka(sekrety["katalog"], "sekrety")
    backup = dane.get("backup")
    if isinstance(backup, dict):
        backup.pop("rclone_exe", None)
        if "zrzuty_katalog_lokalny" in backup:
            backup["zrzuty_katalog_lokalny"] = _bezpieczna_sciezka(
                backup["zrzuty_katalog_lokalny"], "zrzuty"
            )
    web = dane.get("web")
    if isinstance(web, dict) and "baza_kont" in web:
        web["baza_kont"] = _bezpieczna_sciezka(web["baza_kont"], "baza_kont")
    return Konfiguracja(katalog_glowny=katalog, dane_surowe=dane, sciezka_config=plik_config)
