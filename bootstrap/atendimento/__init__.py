"""Ligação do Chatwoot à entrada e à outbox, com resposta fixa do servidor (C0.9; ADR-110).

O `bootstrap/` é o ponto de entrada: abre e confirma cada transação, faz a rede fora delas e liga o
conector da conta às portas do core. Uso e limites em `bootstrap/README.md`.
"""
