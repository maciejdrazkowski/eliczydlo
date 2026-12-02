"""Ekran zastępczy dla ekranów, które jeszcze nie istnieją: widoczny i wyraźnie
oznaczony jako niegotowy, nie jako puste okno udające działanie.

Celowo NIE jest to puste `QWidget` — pokazuje wprost nazwę ekranu i że
nawigacja do niego prowadzi legalnie istniejące, ale jeszcze
niezaimplementowane miejsce, żeby użytkownik nie pomylił tego z awarią."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class EkranNiegotowy(QWidget):
    def __init__(self, nazwa_ekranu: str, parent=None) -> None:
        super().__init__(parent)
        uklad = QVBoxLayout(self)

        naglowek = QLabel(f"<h2>{nazwa_ekranu}</h2>")
        opis = QLabel(
            "Ten ekran jeszcze nie istnieje. Żadna funkcja tego ekranu nie "
            "działa. Użyj CLI (`python -m eliczydlo`) dla tego obszaru."
        )
        opis.setWordWrap(True)
        opis.setObjectName("etykieta_niegotowy")

        uklad.addWidget(naglowek)
        uklad.addWidget(opis)
        uklad.addStretch()
