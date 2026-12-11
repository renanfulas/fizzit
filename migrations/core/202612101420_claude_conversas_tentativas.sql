-- Contador de tentativas do turno (achado A2 do issue #69).
--
-- Cada reivindicação que entrega envelopes ao worker soma uma tentativa; concluir o turno zera.
-- Um turno que sempre cai na etapa 2 (modelo ou rede, C0.9) e nunca conclui chega ao teto
-- (`LimitesDoTurno.tentativas`): a conversa para, com alerta `tentativas_esgotadas` a cada recuo,
-- até o operador rearmá-la. Sem dado do cliente.

ALTER TABLE core.conversas_conversa
    ADD COLUMN tentativas integer NOT NULL DEFAULT 0 CHECK (tentativas >= 0);

COMMENT ON COLUMN core.conversas_conversa.tentativas IS 'classe:interna';
