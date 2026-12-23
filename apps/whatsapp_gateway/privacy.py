"""Página pública de política de privacidade (exigida pela Meta para publicar o app).

Os dados do controlador vêm do ambiente. Se faltar algum, a página não é servida:
uma política sem responsável identificado não tem valor para quem é atendido.
"""
from __future__ import annotations

import html
import os
from typing import Mapping, Optional

REQUIRED_ENV = ("PRIVACY_COMPANY_NAME", "PRIVACY_CNPJ", "PRIVACY_CONTACT_EMAIL")

_PAGE = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Política de Privacidade | Prontto</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font: 17px/1.65 system-ui, sans-serif; max-width: 42rem; margin: 0 auto; padding: 2.5rem 1.25rem 4rem; }}
h1 {{ font-size: 1.8rem; line-height: 1.2; }}
h2 {{ font-size: 1.15rem; margin-top: 2.2rem; }}
li {{ margin: .4rem 0; }}
</style>
</head>
<body>
<h1>Política de Privacidade</h1>
<p>Prontto, atendente de inteligência artificial criado pela {name}<br>Atualizada em 23 de dezembro de 2026</p>

<h2>Quem é responsável pelos seus dados</h2>
<p>O Prontto é desenvolvido pela {name}, CNPJ {cnpj}.</p>
<ul>
<li>Quando você conversa com o número da própria {name}, ela é a controladora dos seus dados.</li>
<li>Quando você conversa com uma empresa que usa o Prontto, essa empresa é a controladora e decide
como seus dados são usados. A {name} trata os dados em nome dela, como operadora.</li>
</ul>
<p>Para qualquer assunto sobre privacidade, escreva para <a href="mailto:{email}">{email}</a>.</p>

<h2>Atendimento automatizado</h2>
<p>As mensagens deste número são respondidas por um assistente de inteligência artificial.
Ele não faz diagnóstico nem substitui a orientação de um profissional. Você pode pedir para
falar com uma pessoa da equipe.</p>

<h2>Quais dados tratamos</h2>
<ul>
<li>Seu número de WhatsApp e seu nome.</li>
<li>O conteúdo das mensagens, dos áudios e das fotos que você envia.</li>
<li>Agendamentos, orçamentos e pagamentos de sinal, incluindo CPF quando necessário para o Pix.</li>
<li>Em atendimentos de saúde e estética, informações que você contar, como gestação, alergias ou
uso de medicamentos, usadas para verificar contraindicações.</li>
</ul>
<p>Envie apenas o necessário para o seu atendimento.</p>

<h2>Para que usamos</h2>
<ul>
<li>Responder dúvidas, apresentar orçamentos e marcar, remarcar ou cancelar horários.</li>
<li>Verificar se um serviço exige avaliação ou cuidado prévio.</li>
<li>Adaptar o atendimento às suas preferências e preocupações.</li>
<li>Confirmar pagamentos e cumprir obrigações legais.</li>
</ul>
<p>Não vendemos seus dados.</p>

<h2>Com quem compartilhamos</h2>
<p>Usamos fornecedores que processam dados para que o atendimento funcione:</p>
<ul>
<li>Mensagens: Meta (WhatsApp).</li>
<li>Inteligência artificial, transcrição e voz: Groq, Deepgram e ElevenLabs, além de
fornecedores equivalentes usados como reserva.</li>
<li>Hospedagem e banco de dados: Fly.io, Supabase e Upstash.</li>
<li>Pagamentos: Asaas, quando houver cobrança por Pix.</li>
</ul>
<p>Parte desses fornecedores processa dados fora do Brasil, principalmente nos Estados Unidos.</p>

<h2>Por quanto tempo guardamos</h2>
<p>O histórico recente da conversa fica em memória temporária, com expiração automática.
Cadastro, orçamentos e agendamentos são mantidos enquanto forem necessários para o atendimento
ou exigidos por lei. As mensagens também ficam no seu WhatsApp, conforme as regras da Meta.</p>

<h2 id="exclusao">Seus direitos e exclusão de dados</h2>
<p>Pela Lei Geral de Proteção de Dados (LGPD), você pode pedir confirmação, acesso, correção,
portabilidade ou exclusão dos seus dados, e retirar um consentimento dado. Escreva para
<a href="mailto:{email}">{email}</a> informando o número de WhatsApp usado no atendimento.
Registros que a lei obriga a manter podem ser conservados pelo prazo exigido. Você também pode
recorrer à Autoridade Nacional de Proteção de Dados (ANPD).</p>
</body>
</html>
"""


def render_privacy_page(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Devolve o HTML da política ou None se faltar algum dado do controlador."""
    source = os.environ if env is None else env
    values = [source.get(key, "").strip() for key in REQUIRED_ENV]
    if not all(values):
        return None
    name, cnpj, email = (html.escape(value) for value in values)
    return _PAGE.format(name=name, cnpj=cnpj, email=email)
