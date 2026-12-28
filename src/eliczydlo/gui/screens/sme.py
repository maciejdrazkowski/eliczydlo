"""Ekran „Podatki i deklaracje > Zwolnienie SME” (art. 113b ustawy o VAT).

Odczyt i zapis idą przez `polecenia` (te same funkcje co strona i CLI `sme`):
`pobierz_stan_sme`, `zapisz_zwolnienie_sme`, `zapisz_kurs_euro_sme`, `zapisz_kurs_waluty_sme`, `popraw_kurs_euro_sme`,
`popraw_kurs_waluty_sme`, `rezygnuj_zwolnienie_sme`, `dezaktywuj_numer_ex_sme`, `wydruk_informacji_sme` i
`zapisz_zlozenie_informacji_sme`.
Ekran nie liczy: kwoty, kurs i zdania o przekroczeniu przychodzą gotowe z usługi. Puste pole
w dialogu zatrzymuje zapis komunikatem, bo numer EX, państwa, dzień i kurs wpisuje człowiek.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import Karta, NakladkaZajetosci, naglowek_ekranu
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import sme as uslugi_sme

_SME_STAN = "sme_stan"
_SME_ZWOLNIENIE = "sme_zwolnienie"
_SME_KURS = "sme_kurs"
_SME_KURS_WALUTY = "sme_kurs_waluty"
_SME_INFORMACJA = "sme_informacja"
_SME_ZLOZENIE = "sme_zlozenie"
_SME_UPRZEDNIE = "sme_uprzednie"
_SME_DEZAKTYWACJA = "sme_dezaktywacja"
_SME_KURS_POPRAW = "sme_kurs_popraw"
_SME_KURS_WALUTY_POPRAW = "sme_kurs_waluty_popraw"
_SME_REZYGNACJA = "sme_rezygnacja"

#: Pola dialogu: (klucz parametru adaptera, etykieta do komunikatu „Uzupełnij”, podpowiedź).
_POLA_ZWOLNIENIA = (
    ("numer_ex", "numer EX", "PLxxxxEX, np. PL123456EX"),
    ("panstwa_tekst", "państwa UE bez Polski", "kody po przecinku, np. DE,CZ"),
    ("od_tekst", "obowiązuje od", "RRRR-MM-DD"),
)
_POLA_KURSU = (
    ("dzien_kursu_tekst", "dzień kursu", "RRRR-MM-DD, pierwszy dzień roku albo najbliższy"),
    ("kurs_tekst", "kurs EUR/PLN", "np. 4,2500"),
    ("zrodlo", "źródło kursu", "np. kurs EBC EUR/PLN z 4.01.2027"),
)
_POLA_KURSU_WALUTY = (
    ("waluta", "waluta", "kod ISO, np. SEK (nie PLN ani EUR)"),
    ("dzien_kursu_tekst", "dzień kursu", "RRRR-MM-DD, pierwszy dzień roku albo najbliższy"),
    ("kurs_tekst", "kurs EBC waluty", "jednostek waluty za 1 euro, np. 11,2345"),
    ("zrodlo", "źródło kursu", "np. kurs EBC SEK z 2.01.2027"),
)
_POLA_ZLOZENIA = (
    ("data_tekst", "dzień złożenia", "RRRR-MM-DD, po końcu kwartału, np. 2027-02-01"),
)
_POLA_UPRZEDNIE = (
    ("data_tekst", "dzień uprzedniego powiadomienia", "RRRR-MM-DD, przed nadaniem numeru EX"),
    ("numer_ex_tekst", "numer EX, którego dotyczy data", "PLxxxxxxEX, dla dezaktywowanego; można pominąć"),
)
_POLA_DEZAKTYWACJI = (
    ("dzien_tekst", "dzień postanowienia", "RRRR-MM-DD, pierwszy dzień bez zwolnienia"),
    ("podstawa", "podstawa z postanowienia", "np. art. 113b ust. 12 pkt 1"),
)
_POLA_KURSU_POPRAW = (
    ("dzien_kursu_tekst", "dzień kursu", "RRRR-MM-DD, pierwszy dzień roku albo najbliższy"),
    ("kurs_tekst", "kurs EUR/PLN", "np. 4,2500"),
    ("zrodlo", "źródło kursu", "np. kurs EBC EUR/PLN z 4.01.2027"),
    ("powod", "powód korekty", "np. literówka w kursie"),
)
_POLA_KURSU_WALUTY_POPRAW = (
    ("waluta", "waluta", "kod ISO, np. SEK (nie PLN ani EUR)"),
    ("dzien_kursu_tekst", "dzień kursu", "RRRR-MM-DD, pierwszy dzień roku albo najbliższy"),
    ("kurs_tekst", "kurs EBC waluty", "jednostek waluty za 1 euro, np. 11,2345"),
    ("zrodlo", "źródło kursu", "np. kurs EBC SEK z 2.01.2027"),
    ("powod", "powód korekty", "np. literówka w kursie"),
)
_POLA_REZYGNACJI = (
    ("panstwa_tekst", "państwa, z których rezygnujesz", "kody po przecinku, np. DE,CZ"),
    ("zlozono_tekst", "dzień zgłoszenia rezygnacji", "RRRR-MM-DD, np. 2027-03-15"),
)
_KWARTALY = ((1, "I kwartał"), (2, "II kwartał"), (3, "III kwartał"), (4, "IV kwartał"))


class _FormularzDialog(QDialog):
    """Pola tekstowe bez wartości startowych: program nie wpisuje numeru, państw ani kursu."""

    def __init__(
        self,
        tytul: str,
        pola: tuple[tuple[str, str, str], ...],
        parent: QWidget | None = None,
        *,
        nieobowiazkowe: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._pola: dict[str, tuple[str, QLineEdit]] = {}
        self._nieobowiazkowe = nieobowiazkowe
        formularz = QFormLayout()
        for klucz, etykieta, podpowiedz in pola:
            edycja = QLineEdit()
            edycja.setPlaceholderText(podpowiedz)
            formularz.addRow(f"{etykieta[0].upper()}{etykieta[1:]}:", edycja)
            self._pola[klucz] = (etykieta, edycja)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def wartosci(self) -> dict[str, str]:
        return {klucz: edycja.text().strip() for klucz, (_, edycja) in self._pola.items()}

    def _sprobuj_zaakceptowac(self) -> None:
        brakujace = [
            etykieta
            for klucz, (etykieta, edycja) in self._pola.items()
            if klucz not in self._nieobowiazkowe and not edycja.text().strip()
        ]
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()


class EkranSme(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._zaslona = NakladkaZajetosci(self)

        self._naglowek = naglowek_ekranu("Podatki i deklaracje — Zwolnienie SME")

        self._rok = QSpinBox()
        self._rok.setRange(2000, 2100)
        self._rok.setValue(date.today().year)
        self._rok.valueChanged.connect(lambda _: self.odswiez())

        self._etykieta_profil = QLabel("")
        self._etykieta_profil.setWordWrap(True)
        self._przycisk_zwolnienie = QPushButton("Wpisz numer EX…")
        self._przycisk_zwolnienie.clicked.connect(self._wpisz_zwolnienie)
        self._przycisk_uprzednie = QPushButton("Data uprzedniego powiadomienia…")
        self._przycisk_uprzednie.clicked.connect(self._wpisz_uprzednie)
        self._przycisk_dezaktywacja = QPushButton("Dezaktywuj numer EX…")
        self._przycisk_dezaktywacja.clicked.connect(self._dezaktywuj)
        self._przycisk_rezygnacja = QPushButton("Rezygnuj ze zwolnienia w państwie…")
        self._przycisk_rezygnacja.clicked.connect(self._rezygnuj)

        self._etykieta_kurs = QLabel("")
        self._etykieta_kurs.setWordWrap(True)
        self._przycisk_kurs = QPushButton("Wpisz kurs euro EBC…")
        self._przycisk_kurs.clicked.connect(self._wpisz_kurs)
        self._przycisk_kurs_waluty = QPushButton("Wpisz kurs EBC waluty…")
        self._przycisk_kurs_waluty.clicked.connect(self._wpisz_kurs_waluty)
        self._przycisk_kurs_popraw = QPushButton("Popraw kurs euro EBC…")
        self._przycisk_kurs_popraw.clicked.connect(self._popraw_kurs)
        self._przycisk_kurs_waluty_popraw = QPushButton("Popraw kurs EBC waluty…")
        self._przycisk_kurs_waluty_popraw.clicked.connect(self._popraw_kurs_waluty)

        self._etykieta_obrot = QLabel("")
        self._etykieta_obrot.setWordWrap(True)
        self._etykieta_przekroczenie = QLabel("")
        self._etykieta_przekroczenie.setWordWrap(True)
        self._etykieta_przekroczenie.setProperty("rola", "ostrzezenie")

        self._kwartal = QComboBox()
        for numer, etykieta in _KWARTALY:
            self._kwartal.addItem(etykieta, numer)
        self._kwartal.setCurrentIndex(-1)
        self._przycisk_informacja = QPushButton("Zapisz informację kwartalną do pliku…")
        self._przycisk_informacja.setProperty("rola", "glowny")
        self._przycisk_informacja.clicked.connect(self._zapisz_informacje)
        self._przycisk_zlozenie = QPushButton("Odnotuj złożenie informacji…")
        self._przycisk_zlozenie.clicked.connect(self._odnotuj_zlozenie)
        self._etykieta_plik = QLabel("")
        self._etykieta_plik.setWordWrap(True)
        # W trybie zdalnym plik leży na serwerze: panel pobiera go i otwiera, jak w innych ekranach.
        self._panel_plikow = PanelPlikowSerwera(watek, self, nazwa_rodzaju="informacja kwartalna SME")

        karta_rok = Karta("Rok")
        karta_rok.dodaj(self._rok)

        karta_profil = Karta("Numer EX i państwa")
        karta_profil.dodaj(self._etykieta_profil)
        karta_profil.dodaj(self._przycisk_zwolnienie)
        karta_profil.dodaj(self._przycisk_uprzednie)
        karta_profil.dodaj(self._przycisk_dezaktywacja)
        karta_profil.dodaj(self._przycisk_rezygnacja)

        karta_kurs = Karta("Kurs euro EBC roku")
        karta_kurs.dodaj(self._etykieta_kurs)
        karta_kurs.dodaj(self._przycisk_kurs)
        karta_kurs.dodaj(self._przycisk_kurs_waluty)
        karta_kurs.dodaj(self._przycisk_kurs_popraw)
        karta_kurs.dodaj(self._przycisk_kurs_waluty_popraw)

        karta_obrot = Karta("Obrót UE wobec limitu")
        karta_obrot.dodaj(self._etykieta_obrot)
        karta_obrot.dodaj(self._etykieta_przekroczenie)

        karta_informacja = Karta("Informacja kwartalna")
        karta_informacja.dodaj(self._kwartal)
        karta_informacja.dodaj(self._przycisk_informacja)
        karta_informacja.dodaj(self._przycisk_zlozenie)
        karta_informacja.dodaj(self._etykieta_plik)
        karta_informacja.dodaj(self._panel_plikow)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        for element in (self._naglowek, karta_rok, karta_profil, karta_kurs, karta_obrot, karta_informacja):
            uklad_tresci.addWidget(element)

        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i odśwież ekran, a stan SME wróci z serwera.",
            parent=self,
        )

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(self._banner_polaczenia)
        uklad.addWidget(przewijanie)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _SME_STAN,
            _SME_ZWOLNIENIE,
            _SME_UPRZEDNIE,
            _SME_DEZAKTYWACJA,
            _SME_KURS,
            _SME_KURS_POPRAW,
            _SME_KURS_WALUTY,
            _SME_KURS_WALUTY_POPRAW,
            _SME_REZYGNACJA,
            _SME_INFORMACJA,
            _SME_ZLOZENIE,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Po podłączeniu sygnałów i routera, jak w `ksiegi_polityka`: szybka odpowiedź
        # wątku roboczego nie może trafić w zero słuchaczy.
        self.odswiez()

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        self._zaslona.pokaz("Wczytywanie zwolnienia SME…")
        self._kontekst.wyslij(self._watek, _SME_STAN, polecenia.pobierz_stan_sme, rok=self._rok.value())

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zasłona schowana tutaj, bo zlecenie z poprzedniego podmiotu nigdy nie wróci na ten ekran.
        self._zaslona.ukryj()
        self._etykieta_profil.setText("")
        self._etykieta_kurs.setText("")
        self._etykieta_obrot.setText("")
        self._etykieta_przekroczenie.setText("")
        self._etykieta_plik.setText("")
        self._panel_plikow.wyczysc()
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _SME_STAN:
            self._banner_polaczenia.hide()
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _SME_ZWOLNIENIE:
            QMessageBox.information(self, "Numer EX zapisany", "Zapisano numer EX i państwa SME.")
            self.odswiez()
        elif id_polecenia == _SME_UPRZEDNIE:
            QMessageBox.information(self, "Data zapisana", "Zapisano datę uprzedniego powiadomienia.")
            self.odswiez()
        elif id_polecenia == _SME_DEZAKTYWACJA:
            QMessageBox.information(self, "Numer EX dezaktywowany", "Zapisano dezaktywację numeru EX.")
            self.odswiez()
        elif id_polecenia == _SME_KURS:
            QMessageBox.information(self, "Kurs zapisany", f"Zapisano kurs euro EBC na rok {self._rok.value()}.")
            self.odswiez()
        elif id_polecenia in (_SME_KURS_POPRAW, _SME_KURS_WALUTY_POPRAW):
            nieaktualne = tuple(wynik) if isinstance(wynik, (tuple, list)) else ()
            if nieaktualne:
                QMessageBox.warning(
                    self,
                    "Kurs poprawiony, sprawdź faktury",
                    "Obrót roku liczy się już nowym kursem. Te sprzedaże mogły dostać numer ze zwolnieniem "
                    "przy starym kursie, sprawdź je:\n" + "\n".join(nieaktualne),
                )
            else:
                QMessageBox.information(self, "Kurs poprawiony", "Zapisano korektę kursu euro EBC.")
            self.odswiez()
        elif id_polecenia == _SME_REZYGNACJA:
            QMessageBox.information(self, "Rezygnacja zapisana", "Zapisano rezygnację ze zwolnienia w państwach.")
            self.odswiez()
        elif id_polecenia == _SME_KURS_WALUTY:
            QMessageBox.information(self, "Kurs zapisany", "Zapisano kurs EBC waluty na ten rok.")
            self.odswiez()
        elif id_polecenia == _SME_ZLOZENIE:
            QMessageBox.information(
                self,
                "Złożenie odnotowane",
                "Odnotowano złożenie informacji kwartalnej. Pozycja kwartału znika ze Skrzynki.",
            )
        elif id_polecenia == _SME_INFORMACJA:
            self._etykieta_plik.setText(f"Zapisano w pliku: {opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)}")
            self._panel_plikow.ustaw_pliki([str(wynik)])

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _SME_STAN:
            # Obrót i kurs poprzedniego roku nie mogą zostać pod nowo wybranym rokiem: stan jest nieznany.
            self._etykieta_profil.setText("NIE WIADOMO: nie wczytano stanu zwolnienia SME.")
            self._etykieta_kurs.setText("")
            self._etykieta_obrot.setText("")
            self._etykieta_przekroczenie.setText("")
        # Odczyt stanu bez połączenia to baner, nie okno błędu. Zapis numeru EX zostaje oknem: odpowiada na czynność użytkownika.
        if id_polecenia == _SME_STAN and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _pokaz_stan(self, stan: uslugi_sme.StanRoku) -> None:
        zwolnienie = stan.zwolnienie
        if zwolnienie is None:
            self._etykieta_profil.setText("Brak numeru EX: zwolnienie SME nie jest wpisane.")
        else:
            uprzednie = (
                "brak daty, wpisz ją przyciskiem poniżej (art. 113b ust. 16)"
                if zwolnienie.uprzednie_powiadomienie is None
                else zwolnienie.uprzednie_powiadomienie.isoformat()
            )
            linie = [
                f"Numer EX: {zwolnienie.numer_ex}",
                f"Państwa: {', '.join(zwolnienie.panstwa)}",
                f"Obowiązuje od: {zwolnienie.od.isoformat()}",
                f"Uprzednie powiadomienie: {uprzednie}",
            ]
            # Państwo po rezygnacji nie jest na liście czynnych, więc jego ostatni dzień idzie osobną linią.
            linie.extend(
                f"Państwo {okres.kod} po rezygnacji: zwolnienie do {okres.do:%d.%m.%Y} włącznie."
                for okres in zwolnienie.okresy
                if okres.do is not None
            )
            if zwolnienie.numer_do is not None:
                linie.append(f"Numer EX dezaktywowany: ostatni dzień ważności {zwolnienie.numer_do:%d.%m.%Y}.")
            self._etykieta_profil.setText("\n".join(linie))

        if stan.kurs is None or stan.kurs_dzien is None or stan.kurs_zrodlo is None:
            self._etykieta_kurs.setText(
                "Brak kursu euro EBC na ten rok. Bez niego program nie przeliczy faktur w walucie na euro do limitu."
            )
        else:
            self._etykieta_kurs.setText(
                f"Kurs EUR/PLN: {stan.kurs_tekst}\n"
                f"Dzień kursu: {stan.kurs_dzien.isoformat()}\n"
                f"Źródło: {stan.kurs_zrodlo}"
            )

        if stan.obrot is None:
            obrot = f"Obrót UE w roku: nie da się policzyć. {stan.brak_obrotu or ''}"
        else:
            obrot = f"Obrót UE w roku: {formatuj_kwote(stan.obrot)} euro"
        limit = "brak w rejestrze reguł" if stan.limit is None else f"{formatuj_kwote(stan.limit)} euro"
        powod = "" if stan.brak_limitu is None else f"\n{stan.brak_limitu}"
        self._etykieta_obrot.setText(f"Limit obrotu UE: {limit}\n{obrot}{powod}")
        self._etykieta_przekroczenie.setText(stan.opis_przekroczenia() or "")

    def _wpisz_zwolnienie(self) -> None:
        dialog = _FormularzDialog("Numer EX i państwa SME", _POLA_ZWOLNIENIA, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_ZWOLNIENIE,
            polecenia.zapisz_zwolnienie_sme,
            opis=f"Zapis numeru EX {wartosci['numer_ex']}.",
            uprzednie_tekst="",
            **wartosci,
        )

    def _wpisz_uprzednie(self) -> None:
        dialog = _FormularzDialog(
            "Data uprzedniego powiadomienia",
            _POLA_UPRZEDNIE,
            self,
            nieobowiazkowe=frozenset({"numer_ex_tekst"}),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_UPRZEDNIE,
            polecenia.ustaw_uprzednie_powiadomienie_sme,
            opis="Zapis daty uprzedniego powiadomienia SME.",
            **dialog.wartosci(),
        )

    def _dezaktywuj(self) -> None:
        dialog = _FormularzDialog("Dezaktywacja numeru EX", _POLA_DEZAKTYWACJI, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_DEZAKTYWACJA,
            polecenia.dezaktywuj_numer_ex_sme,
            opis="Zapis dezaktywacji numeru EX SME.",
            **dialog.wartosci(),
        )

    def _rezygnuj(self) -> None:
        dialog = _FormularzDialog("Rezygnacja ze zwolnienia SME", _POLA_REZYGNACJI, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_REZYGNACJA,
            polecenia.rezygnuj_zwolnienie_sme,
            opis="Zapis rezygnacji ze zwolnienia SME.",
            **dialog.wartosci(),
        )

    def _popraw_kurs_waluty(self) -> None:
        dialog = _FormularzDialog(
            f"Korekta kursu EBC waluty na rok {self._rok.value()}", _POLA_KURSU_WALUTY_POPRAW, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_KURS_WALUTY_POPRAW,
            polecenia.popraw_kurs_waluty_sme,
            opis=f"Korekta kursu EBC waluty na rok {self._rok.value()}.",
            rok=self._rok.value(),
            **dialog.wartosci(),
        )

    def _popraw_kurs(self) -> None:
        dialog = _FormularzDialog(f"Korekta kursu euro EBC na rok {self._rok.value()}", _POLA_KURSU_POPRAW, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_KURS_POPRAW,
            polecenia.popraw_kurs_euro_sme,
            opis=f"Korekta kursu euro EBC na rok {self._rok.value()}.",
            rok=self._rok.value(),
            **dialog.wartosci(),
        )

    def _wpisz_kurs(self) -> None:
        dialog = _FormularzDialog(f"Kurs euro EBC na rok {self._rok.value()}", _POLA_KURSU, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        if not self._potwierdz_kurs(f"euro EUR/PLN {wartosci['kurs_tekst']}", wartosci["dzien_kursu_tekst"]):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_KURS,
            polecenia.zapisz_kurs_euro_sme,
            opis=f"Zapis kursu euro EBC na rok {self._rok.value()}.",
            rok=self._rok.value(),
            **wartosci,
        )

    def _potwierdz_kurs(self, opis_kursu: str, dzien: str) -> bool:
        """Kurs wpływa na każdą fakturę w walucie i na limit, więc program pyta przed zapisem."""
        pytanie = (
            f"Zapisać kurs {opis_kursu} z dnia {dzien} na rok {self._rok.value()}?\n\n"
            "Wpływa na przeliczone faktury i limit. Błędny kurs poprawia się korektą "
            "(„Popraw kurs euro EBC…” albo „Popraw kurs EBC waluty…”)."
        )
        odpowiedz = QMessageBox.question(self, "Potwierdź kurs EBC", pytanie)
        return odpowiedz == QMessageBox.StandardButton.Yes

    def _wpisz_kurs_waluty(self) -> None:
        dialog = _FormularzDialog(
            f"Kurs EBC waluty na rok {self._rok.value()}", _POLA_KURSU_WALUTY, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        opis_kursu = f"EBC {wartosci['waluta'].upper()} {wartosci['kurs_tekst']}"
        if not self._potwierdz_kurs(opis_kursu, wartosci["dzien_kursu_tekst"]):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_KURS_WALUTY,
            polecenia.zapisz_kurs_waluty_sme,
            opis=f"Zapis kursu EBC waluty na rok {self._rok.value()}.",
            rok=self._rok.value(),
            **wartosci,
        )

    def _zapisz_informacje(self) -> None:
        kwartal = self._kwartal.currentData()
        if kwartal is None:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: kwartał.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_INFORMACJA,
            polecenia.wydruk_informacji_sme,
            opis=f"Informacja kwartalna SME za {kwartal} kwartał {self._rok.value()}.",
            rok=self._rok.value(),
            kwartal=int(kwartal),
        )

    def _odnotuj_zlozenie(self) -> None:
        kwartal = self._kwartal.currentData()
        if kwartal is None:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: kwartał.")
            return
        dialog = _FormularzDialog(
            f"Złożenie informacji za {kwartal} kwartał {self._rok.value()}", _POLA_ZLOZENIA, self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _SME_ZLOZENIE,
            polecenia.zapisz_zlozenie_informacji_sme,
            opis=f"Złożenie informacji kwartalnej SME za {kwartal} kwartał {self._rok.value()}.",
            rok=self._rok.value(),
            kwartal=int(kwartal),
            **dialog.wartosci(),
        )

    def _ustaw_zajety(self, zajety: bool) -> None:
        for przycisk in (
            self._przycisk_zwolnienie,
            self._przycisk_uprzednie,
            self._przycisk_dezaktywacja,
            self._przycisk_kurs,
            self._przycisk_kurs_popraw,
            self._przycisk_kurs_waluty,
            self._przycisk_kurs_waluty_popraw,
            self._przycisk_rezygnacja,
            self._przycisk_informacja,
            self._przycisk_zlozenie,
        ):
            przycisk.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Zapisywanie…")
        else:
            self._zaslona.ukryj()
