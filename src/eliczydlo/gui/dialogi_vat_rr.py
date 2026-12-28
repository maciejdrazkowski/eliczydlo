"""Dialogi faktur VAT RR (art. 116 ustawy o VAT): rolnik, wystawienie i zapłata.

Dialogi tylko zbierają tekst z formularza. Walidacja, zapis i księgowanie są w
`uslugi.vat_rr`, wołanej przez `klienci.polecenia` (ta sama droga co CLI i strona)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.uklady import napis_zawijany
from eliczydlo.uslugi.vat_rr import WierszRolnika, WierszRR, etykieta_rolnika, rachunek_do_zapisu


_ZDANIE_BRAK_ODPOWIEDZI_KSEF = "Pole „rolnik wskazał nabywcę w KSeF”: wybierz tak albo nie."


class RolnikRRDialog(QDialog):
    """Dane rolnika ryczałtowego do faktury VAT RR: PESEL albo NIP, rachunek, oświadczenie."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rolnik ryczałtowy (faktura VAT RR)")
        self._nazwa = QLineEdit()
        self._adres = QLineEdit()
        self._pesel = QLineEdit()
        self._nip = QLineEdit()
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("26 cyfr NRB; bez niego zwrot nie wchodzi do odliczenia")
        self._data_oswiadczenia = PoleDatyBezWartosciPoczatkowej()
        self._wskazany_w_ksef = QComboBox()
        self._wskazany_w_ksef.addItem("tak", True)
        self._wskazany_w_ksef.addItem("nie", False)
        # Bez domyślnego wyboru: program nie zgaduje, czy rolnik wskazał nabywcę w KSeF (wtedy faktura idzie przez KSeF).
        self._wskazany_w_ksef.setCurrentIndex(-1)
        formularz = QFormLayout()
        formularz.addRow("Imię i nazwisko / nazwa:", self._nazwa)
        formularz.addRow("Adres:", self._adres)
        formularz.addRow("PESEL:", self._pesel)
        formularz.addRow("NIP (zamiast PESEL):", self._nip)
        formularz.addRow("Rachunek NRB rolnika:", self._rachunek)
        formularz.addRow("Data oświadczenia rolnika:", self._data_oswiadczenia)
        formularz.addRow("Rolnik wskazał nabywcę w KSeF (wtedy faktura idzie przez KSeF):", self._wskazany_w_ksef)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        # Usługa nie ma daty bez wyboru, więc OK czeka na datę oświadczenia rolnika.
        self._ok.setEnabled(False)
        self._data_oswiadczenia.dateChanged.connect(lambda _data: self._ok.setEnabled(self._data_oswiadczenia.wybrano()))
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.dodaj_rolnika_rr` bez kontekstu. Data oświadczenia i odpowiedź o KSeF
        muszą być wybrane: bez nich usługa dostałaby brak daty albo ciche „nie”, więc dialog odmawia."""
        if self._wskazany_w_ksef.currentIndex() < 0:
            raise ValueError(_ZDANIE_BRAK_ODPOWIEDZI_KSEF)
        data = self._data_oswiadczenia.wartosc()
        return {
            "nazwa": self._nazwa.text(),
            "adres": self._adres.text(),
            "pesel": self._pesel.text() or None,
            "nip": self._nip.text() or None,
            "rachunek": self._rachunek.text() or None,
            "data_oswiadczenia": data,
            "wskazany_w_ksef": self._wskazany_w_ksef.currentData(),
        }

    def accept(self) -> None:
        # Odpowiedzi rolnika program nie zgaduje: bez wyboru dialog nie zatwierdza się i mówi, czego brakuje.
        if self._wskazany_w_ksef.currentIndex() < 0:
            QMessageBox.warning(
                self, "Rolnik ryczałtowy", _ZDANIE_BRAK_ODPOWIEDZI_KSEF
            )
            return
        super().accept()


class WystawRRDialog(QDialog):
    """Wystawienie faktury VAT RR poza KSeF: rolnik z listy, dzień nabycia, produkt, ilość i cena netto.
    Dopóki użytkownik nie wybierze rolnika z listy (także gdy lista jest pusta), OK jest wyłączone:
    program nie wybiera rolnika za użytkownika."""

    def __init__(self, rolnicy: Sequence[WierszRolnika], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wystaw fakturę VAT RR")
        self._rolnik = QComboBox()
        for rolnik in rolnicy:
            self._rolnik.addItem(etykieta_rolnika(rolnik), rolnik.id)
        # Bez domyślnego wyboru: QComboBox sam wybrałby pozycję 0, a program nie zgaduje dostawcy.
        self._rolnik.setCurrentIndex(-1)
        self._data_nabycia = PoleDatyBezWartosciPoczatkowej()
        self._data_wystawienia = PoleDatyBezWartosciPoczatkowej()
        self._produkt = QLineEdit()
        self._klasa_jakosc = QLineEdit()
        # Jednostka i związek z dostawą nie mają wartości startowej: faktura z nimi idzie do urzędu.
        self._jednostka = QLineEdit()
        self._jednostka.setPlaceholderText("np. t, kg, szt. (wpisujesz sam)")
        self._ilosc = QLineEdit()
        self._cena = QLineEdit()
        self._zwiazane = QComboBox()
        self._zwiazane.addItem("tak", "tak")
        self._zwiazane.addItem("nie", "nie")
        # Bez domyślnego wyboru: program nie zgaduje, czy zwrot wejdzie do odliczenia (art. 116 ust. 6 pkt 1).
        self._zwiazane.setCurrentIndex(-1)
        self._dostawa_ciagla = QComboBox()
        self._dostawa_ciagla.addItem("tak", "tak")
        self._dostawa_ciagla.addItem("nie", "nie")
        # Ten sam zakaz domyślnego wyboru: termin wystawienia zależy od tego (art. 116 ust. 5b albo 5c).
        self._dostawa_ciagla.setCurrentIndex(-1)
        formularz = QFormLayout()
        formularz.addRow("Rolnik:", self._rolnik)
        formularz.addRow("Dzień nabycia:", self._data_nabycia)
        formularz.addRow("Data wystawienia (najpóźniej 7. dnia):", self._data_wystawienia)
        formularz.addRow("Produkt rolny:", self._produkt)
        formularz.addRow("Klasa lub jakość produktu:", self._klasa_jakosc)
        formularz.addRow("Jednostka miary:", self._jednostka)
        formularz.addRow("Ilość:", self._ilosc)
        formularz.addRow("Cena jednostkowa netto (bez zwrotu):", self._cena)
        formularz.addRow("Nabycie związane z dostawą opodatkowaną (art. 116 ust. 6 pkt 1):", self._zwiazane)
        formularz.addRow("Dostawa ciągła dłuższa niż miesiąc (art. 116 ust. 5c):", self._dostawa_ciagla)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        # OK dopiero po wyborze rolnika z listy (pusta lista też zostaje wyłączona) i po obu datach:
        # usługa nie ma daty bez wyboru, a program jej nie zgaduje.
        self._ok.setEnabled(False)
        self._rolnik.currentIndexChanged.connect(lambda _indeks: self._odswiez_ok())
        self._data_nabycia.dateChanged.connect(lambda _data: self._odswiez_ok())
        self._data_wystawienia.dateChanged.connect(lambda _data: self._odswiez_ok())
        uklad = QVBoxLayout(self)
        if not rolnicy:
            uklad.addWidget(QLabel("Brak rolników ryczałtowych. Najpierw dodaj rolnika przyciskiem „Rolnik VAT RR”."))
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _odswiez_ok(self) -> None:
        self._ok.setEnabled(
            self._rolnik.currentIndex() >= 0 and self._data_nabycia.wybrano() and self._data_wystawienia.wybrano()
        )

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.wystaw_fakture_rr` bez kontekstu. Daty są
        obowiązkowe: brak wyboru to brak daty, a program jej nie zgaduje."""
        return {
            "rolnik_id": None if self._rolnik.currentIndex() < 0 else int(self._rolnik.currentData()),
            "data_nabycia": self._data_nabycia.wartosc(),
            "data_wystawienia": self._data_wystawienia.wartosc(),
            "produkt": self._produkt.text(),
            "klasa_jakosc": self._klasa_jakosc.text(),
            "jednostka": self._jednostka.text(),
            "ilosc": self._ilosc.text(),
            "cena": self._cena.text(),
            "zwiazane_z_dostawa": None if self._zwiazane.currentIndex() < 0 else self._zwiazane.currentData() == "tak",
            "dostawa_ciagla": None if self._dostawa_ciagla.currentIndex() < 0 else self._dostawa_ciagla.currentData() == "tak",
        }


class ZaplataRRDialog(QDialog):
    """Zapłata wybranej, nieopłaconej faktury VAT RR: dzień, forma, rachunek i tytuł przelewu. Tytuł zostaje
    pusty: numer i data faktury są podpowiedzią do przepisania z wyciągu (art. 116 ust. 6 pkt 3 ustawy o VAT).
    Przy gotówce rachunek i tytuł są wyłączone."""

    def __init__(self, faktura: WierszRR, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zapłata faktury VAT RR")
        self._faktura_id = faktura.id
        self._numer = QLabel(f"{faktura.numer} (id {faktura.id})")
        self._data_zaplaty = PoleDatyBezWartosciPoczatkowej()
        self._forma = QComboBox()
        self._forma.addItem("przelew na rachunek rolnika", "przelew")
        self._forma.addItem("gotówka", "gotowka")
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("26 cyfr NRB, tylko przy przelewie")
        #: Tytuł zapisuje fakt zapłaty, więc pole zostaje puste. Numer i datę faktury pokazuje podpowiedź obok do przepisania.
        self._tytul = QLineEdit()
        #: Identyfikator dokumentu zapłaty, gdy tytuł nie niesie numeru faktury: drukuje się na fakturze (pkt 3).
        self._dokument = QLineEdit()
        self._dokument.setPlaceholderText("np. numer przelewu z wyciągu, tylko przy przelewie")
        podpowiedz = faktura.tytul_przelewu_podpowiedz
        self._podpowiedz = napis_zawijany(f"Do przepisania z wyciągu: {podpowiedz}" if podpowiedz else "")
        self._forma.currentIndexChanged.connect(self._odswiez_pola_formy)
        self._ostrzezenie = napis_zawijany(
            "Gotówka nie spełnia art. 116 ust. 6 pkt 2: zwrot nie wejdzie do odliczenia, a zwrot pójdzie w koszt KPiR "
            "w miesiącu wystawienia. Przelew bez tytułu z numerem i datą faktury (pkt 3) też nie daje odliczenia."
        )
        formularz = QFormLayout()
        formularz.addRow("Faktura VAT RR:", self._numer)
        formularz.addRow("Dzień zapłaty:", self._data_zaplaty)
        formularz.addRow("Forma zapłaty:", self._forma)
        formularz.addRow("Rachunek, na który zapłacono:", self._rachunek)
        formularz.addRow("Podpowiedź tytułu:", self._podpowiedz)
        formularz.addRow("Tytuł przelewu (numer i data faktury RR):", self._tytul)
        formularz.addRow("Identyfikator dokumentu zapłaty (na fakturze):", self._dokument)
        formularz.addRow("", self._ostrzezenie)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        # Zapłata bez dnia nie ma daty dla usługi, więc OK czeka na dzień zapłaty.
        self._ok.setEnabled(False)
        self._data_zaplaty.dateChanged.connect(lambda _data: self._ok.setEnabled(self._data_zaplaty.wybrano()))
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _odswiez_pola_formy(self) -> None:
        """Gotówka nie ma rachunku ani tytułu przelewu: pola są wyłączone i nie idą do usługi."""
        przelew = str(self._forma.currentData()) == "przelew"
        self._rachunek.setEnabled(przelew)
        self._tytul.setEnabled(przelew)
        self._dokument.setEnabled(przelew)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.zaplac_fakture_rr` bez kontekstu."""
        przelew = str(self._forma.currentData()) == "przelew"
        return {
            "faktura_rr_id": self._faktura_id,
            "data_zaplaty": self._data_zaplaty.wartosc(),
            "forma": str(self._forma.currentData()),
            "rachunek": (self._rachunek.text() or None) if przelew else None,
            "tytul_przelewu": (self._tytul.text() or None) if przelew else None,
            "dokument_zaplaty": (self._dokument.text().strip() or None) if przelew else None,
        }


class KorektaRRDialog(QDialog):
    """Faktura VAT RR KOREKTA do zaznaczonej faktury pierwotnej: dzień wystawienia korekty, nowa ilość i cena,
    wybór oczywistej omyłki (wymagany, bo od niego zależy miesiąc w KPiR). Zwrot albo dopłatę różnicy po zapłacie
    rozlicza osobny dialog. Nowe wartości i różnicę liczy usługa, nie dialog."""

    def __init__(self, faktura: WierszRR, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Faktura VAT RR KOREKTA")
        self._faktura_id = faktura.id
        self._numer = QLabel(f"{faktura.numer} (id {faktura.id}), netto przed korektą {faktura.wartosc_netto} zł")
        self._data_korekty = PoleDatyBezWartosciPoczatkowej()
        self._ilosc = QLineEdit()
        self._ilosc.setPlaceholderText("ilość po korekcie, np. 10")
        self._cena = QLineEdit()
        self._cena.setPlaceholderText("cena jednostkowa netto po korekcie, np. 100,00")
        self._omylka = QComboBox()
        self._omylka.addItem("tak: oczywista omyłka, różnica w miesiącu pierwotnego kosztu", "tak")
        self._omylka.addItem("nie: różnica w miesiącu otrzymania korekty", "nie")
        self._omylka.setCurrentIndex(-1)
        self._przyczyna = QLineEdit()
        formularz = QFormLayout()
        formularz.addRow("Faktura pierwotna:", self._numer)
        formularz.addRow("Dzień wystawienia korekty:", self._data_korekty)
        formularz.addRow("Nowa ilość:", self._ilosc)
        formularz.addRow("Nowa cena jednostkowa netto:", self._cena)
        formularz.addRow("Oczywista omyłka:", self._omylka)
        formularz.addRow("Przyczyna korekty (drukowana):", self._przyczyna)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        # Usługa nie przyjmie korekty bez dnia, ilości, ceny i wyboru omyłki, więc OK czeka na te cztery pola.
        self._ok.setEnabled(False)
        self._data_korekty.dateChanged.connect(self._odswiez)
        self._ilosc.textChanged.connect(self._odswiez)
        self._cena.textChanged.connect(self._odswiez)
        self._omylka.currentIndexChanged.connect(self._odswiez)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _odswiez(self, *_: object) -> None:
        self._ok.setEnabled(
            self._data_korekty.wybrano()
            and bool(self._ilosc.text().strip())
            and bool(self._cena.text().strip())
            and self._omylka.currentIndex() >= 0
        )

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.skoryguj_fakture_rr` bez kontekstu."""
        return {
            "faktura_rr_id": self._faktura_id,
            "data_wystawienia_korekty": self._data_korekty.wartosc(),
            "ilosc": self._ilosc.text(),
            "cena": self._cena.text(),
            "oczywista_omylka": None if self._omylka.currentIndex() < 0 else self._omylka.currentData() == "tak",
            "przyczyna": self._przyczyna.text() or None,
        }


class RozliczenieKorektyRRDialog(QDialog):
    """Zwrot albo dopłata różnicy zryczałtowanego zwrotu z korekty faktury zapłaconej z odliczeniem. Dzień przepływu,
    rachunek i tytuł albo dokument to dane, których program nie zgaduje. Liczy i decyduje usługa `rozlicz_korekte`."""

    def __init__(self, korekta: WierszRR, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rozliczenie korekty VAT RR")
        self._korekta_id = korekta.id
        self._numer_korekty = korekta.numer
        self._data_przeplywu = PoleDatyBezWartosciPoczatkowej()
        self._data_przeplywu.setToolTip("Dzień, w którym rolnik zwrócił zwrot albo nabywca dopłacił różnicę.")
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("NRB rolnika, na który poszła dopłata (bez tego dopłata nie daje odliczenia)")
        self._tytul = QLineEdit()
        self._tytul.setPlaceholderText("tytuł przelewu z numerem i datą korekty")
        self._dokument = QLineEdit()
        self._dokument.setPlaceholderText("albo identyfikator dokumentu zwrotu lub dopłaty")
        self._dokument_ma_numer = QCheckBox(
            "Dokument zapłaty zawiera numer i datę korekty (art. 116 ust. 6c ustawy o VAT)"
        )
        self._dokument_ma_numer.setChecked(False)
        formularz = QFormLayout()
        formularz.addRow("Korekta:", QLabel(f"{korekta.numer} z dnia {korekta.data_wystawienia}"))
        formularz.addRow("Dzień zwrotu albo dopłaty:", self._data_przeplywu)
        formularz.addRow("Rachunek rolnika (przy dopłacie):", self._rachunek)
        formularz.addRow("Tytuł przelewu:", self._tytul)
        formularz.addRow("Dokument zwrotu albo dopłaty:", self._dokument)
        formularz.addRow(self._dokument_ma_numer)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        # OK czeka tylko na dzień: zwrot gotówką bez tytułu jest dozwolony, a o odliczeniu dopłaty decyduje usługa.
        self._ok.setEnabled(False)
        self._data_przeplywu.dateChanged.connect(lambda _data: self._ok.setEnabled(self._data_przeplywu.wybrano()))
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.rozlicz_korekte_rr` bez kontekstu."""
        return {
            "korekta_id": self._korekta_id,
            "data_przeplywu": self._data_przeplywu.wartosc(),
            "rachunek": self._rachunek.text() or None,
            "tytul_przelewu": self._tytul.text() or None,
            "dokument_zaplaty": self._dokument.text() or None,
            "dokument_ma_numer_korekty": self._dokument_ma_numer.isChecked(),
        }


class CofnijZaplateRRDialog(QDialog):
    """Potwierdzenie cofnięcia zapłaty zaznaczonej faktury VAT RR. Jak przy zapłacie: OK wysyła zlecenie,
    Anuluj nie zmienia nic. Usunięcie zapłaty i storno zwrotu robi usługa."""

    def __init__(self, faktura: WierszRR, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cofnięcie zapłaty faktury VAT RR")
        self._faktura_id = faktura.id
        opis = QLabel(f"Cofnąć zapłatę faktury {faktura.numer} z dnia {faktura.data_zaplaty}?")
        ostrzezenie = QLabel(
            "Zapłata zniknie z faktury i rejestru VAT zakupu, a zwrot wpisany w KPiR zostanie stornowany w miesiącu "
            "wystawienia. Faktura wraca do stanu sprzed zapłaty, a ponowna zapłata przejdzie od nowa."
        )
        ostrzezenie.setWordWrap(True)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addWidget(opis)
        uklad.addWidget(ostrzezenie)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.cofnij_zaplate_rr` bez kontekstu."""
        return {"faktura_rr_id": self._faktura_id}


class ZmienRolnikaRRDialog(QDialog):
    """Zmiana adresu, rachunku i wskazania KSeF wybranego rolnika. Nazwa i identyfikator zostają.
    Rachunek jest wpisany z zapisu rolnika. Pusty rachunek go nie kasuje: usuwa go dopiero osobne zaznaczenie.
    Wskazanie KSeF nie ma wartości startowej: program nie zgaduje, czy rolnik wskazał nabywcę."""

    def __init__(self, rolnicy, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zmiana rolnika VAT RR")
        self._rolnik = QComboBox()
        for rolnik in rolnicy:
            self._rolnik.addItem(f"{rolnik.id}: {rolnik.nazwa}", rolnik.id)
        self._rolnicy = {rolnik.id: rolnik for rolnik in rolnicy}
        self._zapisany_rachunek: str | None = None
        self._rolnik.setCurrentIndex(-1)
        self._adres = QLineEdit()
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("26 cyfr NRB; pusty zostawia zapisany rachunek")
        self._usun_rachunek = QCheckBox("Usuń zapisany rachunek rolnika")
        self._wskazany = QComboBox()
        self._wskazany.addItem("tak", True)
        self._wskazany.addItem("nie", False)
        self._wskazany.setCurrentIndex(-1)
        formularz = QFormLayout()
        formularz.addRow("Rolnik:", self._rolnik)
        formularz.addRow("Adres zamieszkania:", self._adres)
        formularz.addRow("Rachunek NRB:", self._rachunek)
        formularz.addRow("", self._usun_rachunek)
        formularz.addRow("Rolnik wskazał nabywcę w KSeF:", self._wskazany)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self._ok.setEnabled(False)
        self._rolnik.currentIndexChanged.connect(self._wypelnij_rachunek)
        self._rolnik.currentIndexChanged.connect(self._odswiez)
        self._usun_rachunek.toggled.connect(self._rachunek.setDisabled)
        self._wskazany.currentIndexChanged.connect(self._odswiez)
        self._adres.textChanged.connect(self._odswiez)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _odswiez(self, *_: object) -> None:
        self._ok.setEnabled(
            self._rolnik.currentIndex() >= 0 and self._wskazany.currentIndex() >= 0 and bool(self._adres.text().strip())
        )

    def _wypelnij_rachunek(self, *_: object) -> None:
        rolnik = self._rolnicy.get(self._rolnik.currentData())
        self._zapisany_rachunek = None if rolnik is None else rolnik.rachunek
        self._rachunek.setText(self._zapisany_rachunek or "")
        self._usun_rachunek.setChecked(False)

    def _rachunek_do_zapisu(self) -> str | None:
        return rachunek_do_zapisu(self._zapisany_rachunek, self._rachunek.text(), self._usun_rachunek.isChecked())

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.zmien_rolnika_rr` bez kontekstu i konfiguracji."""
        return {
            "rolnik_id": int(self._rolnik.currentData()),
            "adres": self._adres.text(),
            "rachunek": self._rachunek_do_zapisu(),
            "wskazany_w_ksef": bool(self._wskazany.currentData()),
        }
