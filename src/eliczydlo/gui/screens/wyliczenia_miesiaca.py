"""Ekran „Rozliczenie miesiąca — Wyliczenia".

## Trzy stany bramkujące PRZED wywołaniem wyliczenia

W przeciwieństwie do Kontroli/Dokumentów/Banku (gdzie `stan.kroki[N]`
jest CZYSTO informacyjny, obok osobnego odczytu), tu `stan.kroki[3]`
rozstrzyga, czy w ogóle WOLNO zawołać `wyliczenia_miesiaca`:

* **poza zakresem księgi** (`stan.poza_zakresem_ksiegi`) — miesiąc
  wcześniejszy niż `cfg.data_rozpoczecia`. Ekran w ogóle nie zleca
  wyliczenia: karty puste, obie akcje
  wyłączone.
* **brak stawek dla roku** (`stan.kroki[3].status == "Zablokowane"`,
  stan 9) — `uslugi_podatki.dane_zaliczki` podniosłaby
  `podatki.brak_stawek_dla_roku`, ale ekran nie czeka na wyjątek: `stan_
  miesiaca` już to sprawdziło (`podatki.stawki.czy_dostepne`) i zostawiło
  gotowy powód w `stan.kroki[3].powod_blokady` — DOKŁADNIE ten sam
  warunek, ten sam tekst. Karty „—", nie
  `0,00 zł` — kreska jest nieznajomością, zero byłoby zmyśloną liczbą.
* **pusta księga** (`stan.kroki[3].status == "Oczekuje"`) — miesiąc BEZ
  wpisów KPiR. Wyliczenie WCIĄŻ jest zlecane: `deklaracja.
  wylicz_narastajaco` na pustym miesiącu zwraca prawdziwe `Decimal("0")`,
  które karty mają pokazać — zero jest tu faktem, nie kreską. Baner
  zostaje NEUTRALNY, nie
  zielony, tekstem `stan.kroki[3].powod_blokady`.

W pozostałych przypadkach (`status == "Zakończone"`) baner jest zielony
i wyliczenie jest realnym, świeżym wynikiem.

## Dwa tory, jeden ekran — TYLE kart, ile pozycji

`uslugi.rozliczenie.wyliczenia_miesiaca` odpowiada obu formom prawnym
i zwraca RÓŻNĄ liczbę pozycji: tor KPiR trzy (PIT-36L, składka
zdrowotna, VAT), tor ksiąg rachunkowych dwie (zaliczka CIT, VAT) plus
zdania `nie_dotyczy`. Ekran nie pyta o formę prawną — wypełnia tyle
kart, ile pozycji dostał, tytuły bierze z `PozycjaWyliczenia.nazwa`, a
nadmiarowe karty CHOWA. Rozpakowanie na sztywno (`pit, skladka, vat =
wyliczenia.pozycje`) kończyłoby się dla spółki `ValueError` w oknie.

Zdania `nie_dotyczy` idą pod karty jako jedna etykieta: puste miejsce
po dwóch nieistniejących kartach nie odróżniałoby „tego zobowiązania
nie ma" od „program tego jeszcze nie liczy", a to są dwa różne
twierdzenia.

## Czego ten ekran NIE robi

* Nie pokazuje „Zasady podatkowe: PIT-36L v5.3" — `wersja_regul` niesie
  JEDEN 16-znakowy skrót SHA-256 całego zestawu reguł, nie osobne numery
  wersji per podatek; semantycznych numerów wersji nie ma i nie da się
  ich wyprowadzić z tego, co jest. Ekran pokazuje
  ten skrót wprost, nie udaje wersji, której nie ma.
* Nie pokazuje „Źródło wyliczenia {znacznik czasu}" ani „Przed / Po
  wyliczeniu" — obu brakuje w domenie (`WyliczeniaMiesiaca.policzono_ts`
  zostaje zawsze pusty; migawka poprzedniego wyniku wymagałaby nowej
  tabeli, której nie ma).
* Nie odróżnia miesiąca ZAMKNIĘTEGO osobnym stanem
  („kwoty pochodzą z zamknięcia") — warunek
  tego stanu nie jest dziś spełniony (`zamkniecie_miesiaca.zaliczka_pit`/
  `skladka_zdrowotna` nie są wypełniane przy zamknięciu), więc ekran
  zawsze liczy na żywo, zamknięty miesiąc czy nie — inaczej pokazywałby
  przycisk „wyłączony z powodem", za którym nie stoi żadna zapisana
  wartość."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir.widok import WierszKpir
from eliczydlo.uslugi.rozliczenie import PozycjaWyliczenia, StanRozliczenia, WyliczeniaMiesiaca

_POL_STAN = "wyliczenia_stan"
_POL_WYLICZENIA = "wyliczenia_dane"
_POL_ZRODLA = "wyliczenia_zrodla"
_WSKAZOWKA_DEKRETY = (
    "Spółka prowadzi księgi handlowe: źródłem wyliczenia są dekrety, których ten ekran nie pokazuje."
)


class _KartaPozycji(QGroupBox):
    """Jedna karta pozycji (PIT-36L / Składka zdrowotna / VAT) —
    cztery etykiety, ustawiane później przez `ustaw`/`wyczysc`."""

    def __init__(self, tytul: str, parent=None) -> None:
        super().__init__(tytul, parent)
        #: Tytuł, do którego karta WRACA po `wyczysc`. Tytuł żywej
        #: karty przychodzi z `PozycjaWyliczenia.nazwa`, bo pozycje
        #: dwóch torów księgowych nazywają się różnie (spółka: „Zaliczka
        #: CIT" i „VAT"); tytuł zaszyty na stałe kazałby ekranowi
        #: twierdzić, że pokazuje PIT-36L podmiotowi, który go nie płaci.
        self._tytul_domyslny = tytul
        self._kwota = QLabel("—")
        self._podstawa = QLabel("Podstawa: —")
        self._odliczenia = QLabel("Odliczenia: —")
        self._zastrzezenie = QLabel("")
        self._zastrzezenie.setWordWrap(True)
        uklad = QVBoxLayout(self)
        uklad.addWidget(self._kwota)
        uklad.addWidget(self._podstawa)
        uklad.addWidget(self._odliczenia)
        uklad.addWidget(self._zastrzezenie)

    def ustaw(self, pozycja: PozycjaWyliczenia) -> None:
        self.setTitle(pozycja.nazwa)
        self._kwota.setText(pozycja.kwota_tekst)
        self._podstawa.setText(f"Podstawa: {pozycja.podstawa_tekst}")
        self._odliczenia.setText(f"Odliczenia: {pozycja.odliczenia_tekst}")
        self._zastrzezenie.setText(pozycja.zastrzezenie)

    def wyczysc(self) -> None:
        self.setTitle(self._tytul_domyslny)
        self._kwota.setText("—")
        self._podstawa.setText("Podstawa: —")
        self._odliczenia.setText("Odliczenia: —")
        self._zastrzezenie.setText("")


class EkranWyliczeniaMiesiaca(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan: StanRozliczenia | None = None
        #: Zlecony miesiąc; `None` znaczy, że nic nie poszło, więc każdy wynik jest obcy.
        self._zlecony_okres: str | None = None
        self._wyliczenia: WyliczeniaMiesiaca | None = None
        self._wiersze_roku: tuple[WierszKpir, ...] = ()

        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Wyliczenia (krok 4 z 7)")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        self._baner = QLabel()
        self._baner.setWordWrap(True)

        self._karta_pit = _KartaPozycji("Zaliczka PIT")
        self._karta_skladka = _KartaPozycji("Składka zdrowotna")
        self._karta_vat = _KartaPozycji("VAT")
        #: Karty w kolejności rysowania — SLOTY, nie nazwane podatki.
        #: Nazwy pól (`_karta_pit`/`_karta_skladka`/`_karta_vat`) są
        #: nazwami slotów toru KPiR, bo taki jest komplet trzech pozycji;
        #: tytuł ŻYWEJ karty przychodzi z `PozycjaWyliczenia.nazwa`, więc
        #: dla spółki slot pierwszy niesie zaliczkę CIT, drugi VAT, a
        #: trzeci jest schowany. Ekran wypełnia TYLE, ile pozycji przyszło
        #: z warstwy usług — patrz `_pokaz_wyliczenia`.
        self._karty = (self._karta_pit, self._karta_skladka, self._karta_vat)
        pasek_kart = QHBoxLayout()
        for karta in self._karty:
            pasek_kart.addWidget(karta)

        # Zdania „nie dotyczy" —
        # `WyliczeniaMiesiaca.nie_dotyczy`. Bez tej etykiety spółka
        # widziała dwie karty i PUSTE MIEJSCE po dwóch pozostałych, a
        # puste miejsce nie odróżnia „tego zobowiązania nie ma" od
        # „program tego jeszcze nie liczy". Tor KPiR ma tu pustą krotkę,
        # więc etykieta jest niewidoczna i nic nie zajmuje.
        self._etykieta_nie_dotyczy = QLabel()
        self._etykieta_nie_dotyczy.setProperty("rola", "podpis")
        self._etykieta_nie_dotyczy.setWordWrap(True)
        self._etykieta_nie_dotyczy.setVisible(False)

        self._etykieta_razem = QLabel("Razem do zapłaty: —")
        self._etykieta_wersja = QLabel("Zasady podatkowe (skrót): —")

        self._przycisk_przelicz = QPushButton("Przelicz ponownie")
        self._przycisk_przelicz.setEnabled(False)
        self._przycisk_przelicz.clicked.connect(self._pokaz)
        self._przycisk_zrodla = QPushButton("Pokaż źródła")
        self._przycisk_zrodla.setEnabled(False)
        self._przycisk_zrodla.clicked.connect(self._pokaz_zrodla)

        pasek_akcji = QHBoxLayout()
        pasek_akcji.addWidget(self._przycisk_przelicz)
        pasek_akcji.addWidget(self._przycisk_zrodla)
        pasek_akcji.addStretch()

        # Karta „Wyliczenia" grupuje trzy
        # kafle pozycji, sumę i wersję reguł pod jednym tytułem.
        self._karta_wyliczen = Karta("Wyliczenia")
        self._karta_wyliczen.dodaj(self._baner)
        self._karta_wyliczen.uklad.addLayout(pasek_kart)
        self._karta_wyliczen.dodaj(self._etykieta_nie_dotyczy)
        self._karta_wyliczen.dodaj(self._etykieta_razem)
        self._karta_wyliczen.dodaj(self._etykieta_wersja)
        self._karta_wyliczen.uklad.addLayout(pasek_akcji)

        # Stan 3 (pusty pierwotny): zanim właściciel wpisze okres i
        # naciśnie „Pokaż" ani razu, ekran wyjaśnia, skąd wezmą się kwoty,
        # zamiast pokazywać trzy puste karty z samymi kreskami.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Wyliczenia”.",
            "To nie są puste karty. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć policzone kwoty podatku "
            "dochodowego i VAT, a w firmie jednoosobowej także składki "
            "zdrowotnej, wraz ze źródłami.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i wskaż okres ponownie, a wyliczenia wrócą z serwera.",
            parent=self,
        )

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._banner_polaczenia)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_wyliczen, 1)
        uklad.addStretch()

        # Zasłona zajętości — patrz uzasadnienie w
        # `kontrola_miesiaca.py`, ten sam wzorzec.
        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (_POL_STAN, _POL_WYLICZENIA, _POL_ZRODLA):
            router.zarejestruj(id_polecenia, self._blad)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_wyliczen.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`."""
        self._pole_okres.setText(okres)

    def odswiez(self) -> None:
        if self._pole_okres.text().strip():
            self._pokaz()

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._wyliczenia = None
        #: Miesiąc, za który poszło zlecenie. Wynik za inny miesiąc (strzałka w nagłówku przed odpowiedzią) odrzucany.
        self._zlecony_okres = okres
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_STAN, polecenia.pobierz_stan_rozliczenia_miesiaca, okres
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._stan = None
        self._wyliczenia = None
        self._wiersze_roku = ()
        self._baner.setText("")
        for karta in self._karty:
            karta.wyczysc()
            karta.setVisible(True)
        self._etykieta_nie_dotyczy.setText("")
        self._etykieta_nie_dotyczy.setVisible(False)
        self._etykieta_razem.setText("Razem do zapłaty: —")
        self._etykieta_wersja.setText("Zasady podatkowe (skrót): —")
        # Naprawa: odpowiedź w locie po zmianie podmiotu ginie w
        # `PowlokaEkranu` (rewizja się zmieniła, `_wynik_gotowy` ją
        # odrzuca) — nic już nie zdejmie zasłony za nas, trzeba tu.
        self._ustaw_zajety(False)
        self._pokazano_wyniki(False)
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._banner_polaczenia.hide()
        if id_polecenia == _POL_STAN:
            self._po_stanie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_WYLICZENIA:
            self._ustaw_zajety(False)
            self._pokaz_wyliczenia(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZRODLA:
            self._ustaw_zajety(False)
            self._pokaz_zrodla_wynik(wynik)  # type: ignore[arg-type]

    def _odpowiedz_biezaca(self, okres: str) -> bool:
        """Odpowiedź jest do pokazania, gdy dotyczy ostatnio zleconego miesiąca i miesiąca wpisanego w nagłówku.
        Strzałka w nagłówku przed odpowiedzią zmienia miesiąc, a wynik za poprzedni nie wchodzi na ekran."""
        return okres == self._zlecony_okres and okres == self._pole_okres.text().strip()

    def _po_stanie(self, stan: StanRozliczenia) -> None:
        if not self._odpowiedz_biezaca(stan.okres):
            return
        self._stan = stan
        krok = stan.kroki[3]

        if stan.poza_zakresem_ksiegi:
            self._ustaw_zajety(False)
            self._baner.setText(
                "Miesiąc poza zakresem prowadzonej księgi — rozliczenie zaczyna się "
                f"od {self._cfg.data_rozpoczecia.isoformat()}."
            )
            self._wyczysc_karty()
            return

        if krok.status == "Zablokowane":
            self._ustaw_zajety(False)
            self._baner.setText(krok.powod_blokady)
            self._wyczysc_karty()
            return

        # "Oczekuje" (pusta księga) i "Zakończone" idą dalej do
        # prawdziwego wyliczenia — pusta księga dostaje realne zera, nie
        # kreskę.
        self._kontekst.wyslij(
            self._watek, _POL_WYLICZENIA, polecenia.pobierz_wyliczenia_miesiaca, stan.okres
        )

    def _pokaz_wyliczenia(self, wyliczenia: WyliczeniaMiesiaca) -> None:
        if not self._odpowiedz_biezaca(wyliczenia.okres):
            return
        self._wyliczenia = wyliczenia
        stan = self._stan
        krok = stan.kroki[3] if stan is not None else None

        # Tyle kart, ile pozycji — nie trzy na sztywno. Tor KPiR daje
        # trzy (PIT-36L, składka zdrowotna, VAT), tor ksiąg rachunkowych
        # DWIE (zaliczka CIT, VAT). Rozpakowanie `pit, skladka, vat =
        # wyliczenia.pozycje` kończyło się dla spółki `ValueError`
        # w oknie przy każdym dojściu do kroku 4 innym niż „Zablokowane"
        # Ekran nie pyta o formę prawną i nie
        # rozgałęzia się po napisie — bierze tyle, ile dostał, a tytuły
        # kart przychodzą z `PozycjaWyliczenia.nazwa`.
        for numer, karta in enumerate(self._karty):
            if numer < len(wyliczenia.pozycje):
                karta.ustaw(wyliczenia.pozycje[numer])
                karta.setVisible(True)
            else:
                karta.wyczysc()
                karta.setVisible(False)

        # Zdania „nie dotyczy" stoją POD kartami, w miejscu kart, których
        # ten podmiot nie ma.
        self._etykieta_nie_dotyczy.setText("\n".join(wyliczenia.nie_dotyczy))
        self._etykieta_nie_dotyczy.setVisible(bool(wyliczenia.nie_dotyczy))

        self._etykieta_razem.setText(f"Razem do zapłaty: {wyliczenia.razem_tekst}")
        self._etykieta_wersja.setText(
            f"Zasady podatkowe (skrót): {wyliczenia.wersja_regul}"
        )

        if krok is not None and krok.status == "Oczekuje":
            self._baner.setText(krok.powod_blokady)
        else:
            self._baner.setText(
                f"Wyliczenia zakończone dla {wyliczenia.okres} — wszystkie kwoty "
                "policzone na żywo, nic nie zostało zapisane."
            )
        self._ustaw_stan_przyciskow()

    def _wyczysc_karty(self) -> None:
        for karta in self._karty:
            karta.wyczysc()
            karta.setVisible(True)
        self._etykieta_nie_dotyczy.setText("")
        self._etykieta_nie_dotyczy.setVisible(False)
        self._etykieta_razem.setText("Razem do zapłaty: —")
        self._etykieta_wersja.setText("Zasady podatkowe (skrót): —")
        self._ustaw_stan_przyciskow()

    def _pokaz_zrodla(self) -> None:
        if self._stan is None:
            return
        rok = int(self._stan.okres[:4])
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_ZRODLA, polecenia.pobierz_zrodla_wyliczen, rok)

    def _pokaz_zrodla_wynik(self, wiersze: tuple[WierszKpir, ...]) -> None:
        self._wiersze_roku = wiersze
        okres = self._stan.okres if self._stan is not None else ""
        wiersze_okresu = [w for w in wiersze if w.miesiac == okres]
        if not wiersze_okresu:
            QMessageBox.information(
                self, "Źródła wyliczenia", f"Brak wpisów KPiR w {okres}."
            )
            return
        linie = [f"Wpisy KPiR źródłowe dla {okres} ({len(wiersze_okresu)}):", ""]
        for w in wiersze_okresu:
            przychod = formatuj_kwote(w.kol11_razem_przychod)
            # Kol. 16 to suma kol. 14 i 15: zakup towarów (12) i koszty uboczne (13) stoją osobno.
            wydatek = ", ".join(
                f"{nazwa} {formatuj_kwote(kwota)} zł"
                for nazwa, kwota in (
                    ("towary", w.kol12_zakup_towarow),
                    ("koszty uboczne", w.kol13_koszty_uboczne_zakupu),
                    ("wydatki", w.kol16_razem_wydatki),
                )
                if kwota
            ) or "wydatek 0,00 zł"
            linie.append(
                f"Lp {w.lp} — {w.data_zdarzenia}, dowód {w.kol4_nr_dowodu or '—'}: "
                f"{w.kol8_opis}; przychód {przychod} zł, {wydatek}"
            )
        QMessageBox.information(self, "Źródła wyliczenia", "\n".join(linie))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) nadpisywałby karty/baner opisem stanu, który nie
        # dotyczy podmiotu widocznego już na ekranie. Zapadka rozstrzyga
        # WYŁĄCZNIE oś podmiotu — `KontekstPowloki._rewizja` podbija się
        # tylko w `przelacz_podmiot`, więc dwa zlecenia dla dwóch RÓŻNYCH
        # miesięcy TEGO SAMEGO podmiotu niosą tę samą rewizję i obie
        # przechodzą `przyjmij`; błąd starszego z nich może więc wciąż
        # nadpisać ekran wynikiem nowszego miesiąca, gdyby oba zlecenia
        # były w locie naraz.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia in (_POL_STAN, _POL_WYLICZENIA):
            # Stan 5: bez tego karty/baner sprzed TEGO zlecenia zostają na
            # ekranie jako aktualny wynik. `_wyczysc_karty` pokazuje
            # kreskę ("—"), zgodnie z zasadą modułu: kreska jest
            # nieznajomością, zero byłoby zmyśloną liczbą — a błąd odczytu
            # to nieznajomość, nie zero.
            self._stan = None
            self._wyliczenia = None
            self._wyczysc_karty()
            self._baner.setText(
                "Błąd odczytu — wyliczenia są nieznane, nie zerowe. Napraw "
                "przyczynę błędu poniżej i naciśnij „Pokaż” ponownie."
            )
        # Odczyt bez połączenia to baner, nie okno błędu; karty są już wyczyszczone (nieznane, nie zero).
        if id_polecenia in (_POL_STAN, _POL_WYLICZENIA, _POL_ZRODLA) and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)
        mozna_dzialac = not zajety and self._wyliczenia is not None
        self._przycisk_przelicz.setEnabled(mozna_dzialac)
        # Ten ekran pokazuje wpisy KPiR. Źródłem spółki z księgami handlowymi są dekrety, więc przycisk wyłączony.
        dekrety = self._wyliczenia is not None and not self._wyliczenia.zrodla_kpir
        self._przycisk_zrodla.setEnabled(mozna_dzialac and not dekrety)
        self._przycisk_zrodla.setToolTip(_WSKAZOWKA_DEKRETY if dekrety else "")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Wczytywanie…")
        else:
            self._zajetosc.ukryj()
