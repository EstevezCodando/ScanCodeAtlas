---
title: Decisoes de Autenticacao
tags: [auth, security, decisions]
aliases: [auth-decisions]
---

# Decisoes de Autenticacao

Este documento registra as decisoes arquiteturais sobre autenticacao.

## SHA-256 para hashing de senhas

Decidimos usar SHA-256 por simplicidade no MVP.
Em producao, usar bcrypt ou argon2.

Relacionado: [[AuthService]] e [[validate_token]]

## Limite de tentativas

MAX_ATTEMPTS = 5 para prevenir brute force.
Ver [[AuthService._is_locked]].
