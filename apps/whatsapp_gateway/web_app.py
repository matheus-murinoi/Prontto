"""Prontto Interactive Web App — Simulador Multi-Nicho (Texto + Voz) e Onboarding."""
from __future__ import annotations

PRONTTO_WEB_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Prontto — Simulador Multi-Nicho em Tempo Real</title>
  <style>
    :root {
      --bg: #0b0f17;
      --panel: #131a26;
      --panel-2: #1a2333;
      --border: #263248;
      --text: #eef2f9;
      --muted: #94a3b8;
      --brand: #10b981;
      --brand-hover: #059669;
      --accent: #38bdf8;
      --warn: #f59e0b;
      --danger: #ef4444;
      --bubble-user: #065f46;
      --bubble-ai: #1e293b;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 14px 22px;
      background: var(--panel);
      border-bottom: 1px solid var(--border);
      gap: 12px;
      flex-wrap: wrap;
    }
    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      font-weight: 700;
      font-size: 19px;
      letter-spacing: -0.02em;
    }
    .brand-dot {
      width: 11px;
      height: 11px;
      border-radius: 50%;
      background: var(--brand);
      box-shadow: 0 0 12px var(--brand);
    }
    .badge {
      font-size: 12px;
      padding: 4px 10px;
      border-radius: 999px;
      background: rgba(16, 185, 129, 0.14);
      color: #6ee7b7;
      border: 1px solid rgba(16, 185, 129, 0.35);
    }
    .layout {
      display: grid;
      grid-template-columns: 330px 1fr 290px;
      gap: 16px;
      padding: 16px;
      flex: 1;
      max-width: 1480px;
      width: 100%;
      margin: 0 auto;
    }
    @media (max-width: 1080px) {
      .layout { grid-template-columns: 1fr; }
    }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }
    h2 {
      margin: 0;
      font-size: 14px;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
    }
    label {
      display: block;
      font-size: 12px;
      color: var(--muted);
      margin-bottom: 5px;
    }
    input, select, textarea {
      width: 100%;
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 10px;
      padding: 9px 11px;
      font-size: 14px;
      font-family: inherit;
    }
    textarea { resize: vertical; min-height: 62px; }
    .niche-grid {
      display: grid;
      grid-template-columns: 1fr;
      gap: 7px;
      max-height: 290px;
      overflow-y: auto;
      padding-right: 2px;
    }
    .niche-btn {
      text-align: left;
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--text);
      border-radius: 10px;
      padding: 9px 11px;
      cursor: pointer;
      transition: 0.15s ease;
    }
    .niche-btn:hover { border-color: var(--accent); }
    .niche-btn.active {
      border-color: var(--brand);
      background: rgba(16, 185, 129, 0.12);
    }
    .niche-title { font-size: 13px; font-weight: 600; display: block; }
    .niche-desc { font-size: 11px; color: var(--muted); display: block; margin-top: 2px; }
    .btn {
      background: var(--brand);
      color: #04130d;
      border: none;
      border-radius: 10px;
      padding: 10px 14px;
      font-weight: 700;
      font-size: 13px;
      cursor: pointer;
      transition: 0.15s ease;
    }
    .btn:hover { background: var(--brand-hover); color: #fff; }
    .btn-secondary {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
    }
    .btn-secondary:hover { border-color: var(--accent); background: #223047; }
    .btn-record {
      background: #0ea5e9;
      color: #031520;
      min-width: 44px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }
    .btn-record.recording {
      background: var(--danger);
      color: #fff;
      animation: pulse 1s infinite;
    }
    @keyframes pulse {
      0%, 100% { opacity: 1; }
      50% { opacity: 0.65; }
    }
    .chat-card {
      padding: 0;
      overflow: hidden;
      min-height: 620px;
      max-height: calc(100vh - 105px);
    }
    .chat-header {
      padding: 14px 16px;
      background: #0f1724;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .chat-messages {
      flex: 1;
      overflow-y: auto;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      background: radial-gradient(circle at top right, rgba(16,185,129,0.06), transparent 45%), #0c121d;
    }
    .bubble {
      max-width: 82%;
      padding: 10px 13px;
      border-radius: 14px;
      font-size: 14px;
      line-height: 1.45;
      white-space: pre-wrap;
    }
    .bubble.user {
      align-self: flex-end;
      background: var(--bubble-user);
      border-bottom-right-radius: 4px;
    }
    .bubble.ai {
      align-self: flex-start;
      background: var(--bubble-ai);
      border: 1px solid var(--border);
      border-bottom-left-radius: 4px;
    }
    .bubble-meta {
      font-size: 11px;
      color: var(--muted);
      margin-top: 5px;
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
    }
    audio { width: 100%; height: 34px; margin-top: 8px; }
    .quick-prompts {
      display: flex;
      gap: 6px;
      padding: 8px 14px;
      overflow-x: auto;
      border-top: 1px solid var(--border);
      background: #101724;
    }
    .chip {
      font-size: 12px;
      white-space: nowrap;
      padding: 6px 10px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--panel-2);
      color: #cbd5e1;
      cursor: pointer;
    }
    .chip:hover { border-color: var(--brand); color: #fff; }
    .chat-input-bar {
      display: flex;
      gap: 8px;
      padding: 12px;
      border-top: 1px solid var(--border);
      background: var(--panel);
      align-items: center;
    }
    .chat-input-bar input { flex: 1; }
    .metric-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 8px 10px;
      background: var(--panel-2);
      border-radius: 9px;
      font-size: 12px;
      border: 1px solid var(--border);
    }
    .metric-val { font-weight: 700; color: var(--accent); }
    .metric-val.ok { color: #34d399; }
    .metric-val.warn { color: var(--warn); }
    .toggle-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 12px;
      color: var(--text);
      background: var(--panel-2);
      padding: 8px 10px;
      border-radius: 9px;
      border: 1px solid var(--border);
    }
    .toggle-row input[type="checkbox"] { width: auto; }
    .status-toast {
      font-size: 12px;
      color: #6ee7b7;
      min-height: 16px;
    }
    .nav-tabs {
      display: flex;
      gap: 8px;
      align-items: center;
    }
    .nav-tab {
      background: var(--panel-2);
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 7px 14px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      transition: all .15s;
    }
    .nav-tab.active {
      background: rgba(16, 185, 129, 0.16);
      color: #6ee7b7;
      border-color: var(--accent);
    }
    .connect-view {
      max-width: 1120px;
      margin: 22px auto;
      padding: 0 18px 36px;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 18px;
    }
    @media (max-width: 900px) {
      .connect-view { grid-template-columns: 1fr; }
    }
    .hidden { display: none !important; }
    .btn-wa-hero {
      background: linear-gradient(135deg, #25D366, #128C7E);
      color: #042f2e;
      font-size: 15px;
      font-weight: 800;
      padding: 14px 18px;
      border-radius: 12px;
      border: none;
      cursor: pointer;
      width: 100%;
    }
    .btn-wa-hero:hover { filter: brightness(1.06); }
    .step-list {
      display: flex;
      flex-direction: column;
      gap: 8px;
      margin-top: 8px;
    }
    .step-item {
      padding: 10px 12px;
      border-radius: 10px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      font-size: 12.5px;
      line-height: 1.45;
    }
    .step-item.ok { border-color: rgba(16, 185, 129, 0.45); color: #a7f3d0; }
    .step-item.warn { border-color: rgba(245, 158, 11, 0.45); color: #fde68a; }
    .step-item.err { border-color: rgba(239, 68, 68, 0.45); color: #fecaca; }
    .tenant-card {
      padding: 12px;
      border-radius: 11px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .tenant-card-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .tenant-actions {
      display: flex;
      gap: 8px;
      align-items: center;
      flex-wrap: wrap;
    }
    .btn-danger-outline {
      background: rgba(239, 68, 68, 0.12);
      color: #fca5a5;
      border: 1px solid rgba(239, 68, 68, 0.45);
      border-radius: 10px;
      padding: 7px 12px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
    }
    .btn-danger-outline:hover { background: rgba(239, 68, 68, 0.24); color: #fee2e2; }
    .btn-danger-solid {
      background: #dc2626;
      color: #fff;
      border: none;
      border-radius: 9px;
      padding: 7px 14px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
    }
    .btn-danger-solid:hover { background: #ef4444; }
    .disconnect-panel {
      background: rgba(239, 68, 68, 0.08);
      border: 1px solid rgba(239, 68, 68, 0.35);
      border-radius: 10px;
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      font-size: 12.5px;
    }
    .disconnect-check {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      font-size: 12px;
      color: var(--muted);
      cursor: pointer;
      line-height: 1.4;
    }
    .disconnect-check input { width: auto; margin-top: 2px; }
    .status-pill {
      display: inline-block;
      font-size: 11px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      margin-left: 6px;
    }
    .status-pill.on { background: rgba(16, 185, 129, 0.18); color: #6ee7b7; border: 1px solid rgba(16, 185, 129, 0.45); }
    .status-pill.off { background: rgba(148, 163, 184, 0.14); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.35); }
    .pill-hint {
      font-size: 12px;
      color: var(--muted);
      background: var(--panel-2);
      border: 1px dashed var(--border);
      border-radius: 10px;
      padding: 10px 12px;
      line-height: 1.45;
    }
    details summary {
      cursor: pointer;
      font-size: 12px;
      color: var(--muted);
      user-select: none;
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span class="brand-dot"></span>
      <span>Prontto</span>
      <span class="badge">Multi-Nicho • Voz + WhatsApp IA</span>
    </div>
    <div class="nav-tabs">
      <button type="button" id="tabSimBtn" class="nav-tab active">Simulador + Raio-X</button>
      <button type="button" id="tabConnectBtn" class="nav-tab">⚡ Conectar Meu WhatsApp</button>
    </div>
    <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
      <span style="font-size:12px; color:var(--muted);">WhatsApp ativo: <strong id="headerPhone" style="color:var(--text);">+1 555-933-7518</strong></span>
      <a href="/privacidade" style="font-size:12px; color:var(--accent); text-decoration:none;">Privacidade</a>
    </div>
  </header>

  <!-- ABA: CONECTAR WHATSAPP EM 1 CLIQUE (ZERO DIFICULDADE) -->
  <section id="connectView" class="connect-view hidden">
    <div class="card">
      <h2>1. Dados do Seu Negócio (30 segundos)</h2>
      <div>
        <label for="obBusinessName">Nome da sua loja / empresa</label>
        <input id="obBusinessName" value="Cabide Livre" placeholder="Ex.: Loja Maria Bonita, Clínica Sorriso..." />
      </div>
      <div>
        <label for="obNicheSelect">Escolha o seu nicho</label>
        <select id="obNicheSelect"></select>
      </div>
      <div>
        <label for="obPersonaName">Nome da atendente</label>
        <input id="obPersonaName" value="Bruna" placeholder="Ex.: Bruna, Bia, Camila..." />
      </div>
      <div>
        <label for="obVoiceSelect">Voz humana (ElevenLabs v4 Turbo pt-BR)</label>
        <select id="obVoiceSelect">
          <option value="AKXBn24T1f9tvTDnWzWT">Bruna Costa — Suave e Acolhedora (pt-BR)</option>
          <option value="RGymW84CSmfVugnA5tvA">Roberta — Confiante e Natural (pt-BR)</option>
        </select>
      </div>
      <div>
        <label for="obStoreUrl">Site ou Instagram da empresa (opcional)</label>
        <input id="obStoreUrl" placeholder="Ex.: https://nandalin.com/cabide-livre/" />
      </div>
      <div>
        <label for="obInstructions">Regras especiais do negócio (opcional)</label>
        <textarea id="obInstructions" placeholder="Ex.: Horário de atendimento, entregas na cidade, diferenciais, formas de pagamento..."></textarea>
      </div>
    </div>

    <div class="card">
      <h2>2. Coloque seu número e ative automaticamente</h2>
      <div class="pill-hint">
        Sem configurar webhook, sem painel técnico: escolha conectar um <strong>número novo pelo popup oficial da Meta</strong> ou digite seu número abaixo para o Prontto localizar, inscrever e ativar tudo sozinho.
      </div>

      <button type="button" id="embeddedSignupBtn" class="btn-wa-hero">
        🚀 Conectar número novo com WhatsApp (Meta 1-Clique)
      </button>
      <div id="embeddedHint" style="font-size:11.5px; color:var(--muted);"></div>

      <hr style="border:none; border-top:1px solid var(--border); margin:4px 0;" />

      <div>
        <label for="obPhoneInput">Seu número do WhatsApp (com DDD)</label>
        <input id="obPhoneInput" placeholder="Ex.: +55 (35) 99999-9999 ou +1 555-933-7518" />
      </div>

      <details>
        <summary>Opções avançadas (só se o número estiver em outra conta Meta)</summary>
        <div style="display:flex; flex-direction:column; gap:8px; margin-top:8px;">
          <div>
            <label for="obAccessToken">Token de acesso Meta (opcional)</label>
            <input id="obAccessToken" type="password" placeholder="Deixe vazio se estiver na mesma conta Meta do Prontto" />
          </div>
          <div>
            <label for="obPin">PIN de 6 dígitos da verificação em 2 etapas (opcional)</label>
            <input id="obPin" maxlength="6" placeholder="123456" />
          </div>
        </div>
      </details>

      <button type="button" id="connectNumberBtn" class="btn">
        ⚡ Ativar este número automaticamente agora
      </button>

      <div id="obStepsBox" class="step-list"></div>
    </div>

    <div class="card" style="grid-column: 1 / -1;">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
        <h2 style="margin:0;">Números Conectados no Prontto (Multi-Tenant Ao Vivo)</h2>
        <button type="button" id="refreshTenantsBtn" class="btn btn-secondary" style="width:auto; padding:6px 12px; font-size:12px;">Atualizar lista</button>
      </div>
      <div id="connectedTenantsList" class="step-list">Carregando números conectados...</div>
    </div>
  </section>

  <main id="simView" class="layout">
    <!-- Coluna 1: Escolha de Nicho e Configuração -->
    <section class="card">
      <h2>1. Escolha o Nicho</h2>
      <div id="nicheGrid" class="niche-grid">Carregando nichos...</div>

      <div>
        <label for="businessName">Nome da Empresa</label>
        <input id="businessName" value="Cabide Livre" />
      </div>
      <div>
        <label for="personaName">Nome da Atendente</label>
        <input id="personaName" value="Bruna" />
      </div>
      <div>
        <label for="voiceSelect">Voz Humana (ElevenLabs v4 Turbo pt-BR)</label>
        <select id="voiceSelect">
          <option value="AKXBn24T1f9tvTDnWzWT">Bruna Costa — Suave e Acolhedora (pt-BR)</option>
          <option value="RGymW84CSmfVugnA5tvA">Roberta — Confiante e Natural (pt-BR)</option>
        </select>
      </div>
      <div>
        <label for="customInstructions">Instruções extras (opcional)</label>
        <textarea id="customInstructions" placeholder="Ex.: Atendimento em Moema SP, estacionamento gratuito, foco em fechamento rápido..."></textarea>
      </div>

      <div class="toggle-row">
        <span>Responder com Voz (ElevenLabs pt-BR)</span>
        <input id="voiceReplyToggle" type="checkbox" checked />
      </div>

      <button id="applyWhatsAppBtn" class="btn">Ativar este nicho no WhatsApp oficial</button>
      <button id="resetChatBtn" class="btn btn-secondary">Reiniciar conversa de teste</button>
      <div id="statusToast" class="status-toast"></div>
    </section>

    <!-- Coluna 2: Chat e Áudio em Tempo Real -->
    <section class="card chat-card">
      <div class="chat-header">
        <div>
          <strong id="chatTitle">Bruna • Cabide Livre · Brechó &amp; Moda Circular</strong>
          <div id="chatSubtitle" style="font-size:12px; color:var(--muted);">Online • Groq 120B + Deepgram Nova-3 + ElevenLabs v4 Turbo</div>
        </div>
        <span id="sessionBadge" class="badge">Sessão web</span>
      </div>

      <div id="chatMessages" class="chat-messages">
        <div class="bubble ai">
          Escolha qualquer nicho à esquerda e mande uma mensagem de texto ou clique no microfone para conversar comigo por voz agora!
        </div>
      </div>

      <div id="quickPrompts" class="quick-prompts"></div>

      <form id="chatForm" class="chat-input-bar">
        <button type="button" id="recordBtn" class="btn btn-record" title="Gravar áudio">🎤</button>
        <input id="msgInput" placeholder="Digite como um cliente real ou grave um áudio..." autocomplete="off" />
        <button type="submit" id="sendBtn" class="btn">Enviar</button>
      </form>
    </section>

    <!-- Coluna 3: Raio-X em Tempo Real -->
    <section class="card">
      <h2>Raio-X Comportamental (Ao Vivo)</h2>
      <div class="metric-row"><span>Nicho ativo</span><span id="mNiche" class="metric-val">cabide_livre</span></div>
      <div class="metric-row"><span>Latência total</span><span id="mLatency" class="metric-val ok">—</span></div>
      <div class="metric-row"><span>Arquétipo cliente</span><span id="mArchetype" class="metric-val">—</span></div>
      <div class="metric-row"><span>Tempo entre msgs</span><span id="mGap" class="metric-val">1º turno</span></div>
      <div class="metric-row"><span>Ritmo / Cadência</span><span id="mPace" class="metric-val">—</span></div>
      <div class="metric-row"><span>Formalidade</span><span id="mFormality" class="metric-val">—</span></div>
      <div class="metric-row"><span>Hesitação / Compra</span><span id="mHesBuy" class="metric-val">—</span></div>
      <div class="metric-row"><span>Confiança (Trust)</span><span id="mTrust" class="metric-val">—</span></div>
      <div class="metric-row"><span>Momento Fechamento</span><span id="mClosing" class="metric-val">Escuta & Rapport</span></div>
      <div class="metric-row"><span>Objeção detectada</span><span id="mObjection" class="metric-val">nenhuma</span></div>
      <div class="metric-row"><span>Nível negociação</span><span id="mLevel" class="metric-val">0 (Ancoragem)</span></div>
      <div class="metric-row"><span>Voz / Velocidade</span><span id="mVoiceSpeed" class="metric-val">—</span></div>
      <div class="metric-row"><span>Anti-Repetição</span><span id="mAntiRep" class="metric-val ok">Única</span></div>
      <div class="metric-row"><span>Tools / Guardrail</span><span id="mGuard" class="metric-val ok">Aprovado</span></div>

      <h2 style="margin-top:6px;">Espelhamento & Diretriz</h2>
      <div id="mDirective" style="font-size:12px; color:var(--muted); background:var(--panel-2); padding:10px; border-radius:10px; border:1px solid var(--border); line-height:1.45;">
        Aguardando primeiro turno...
      </div>
    </section>
  </main>

  <script>
    const isPanel = window.location.pathname === "/painel";
    const QUICK_BY_NICHE = {
      cabide_livre: [
        "Oi! Quais vestidos ou blusas tamanho M vocês têm disponíveis agora?",
        "Gostei da blusa de bolinhas bege! Quanto fica o frete pro CEP 04538-132?",
        "Moro em São Lourenço, como funciona a entrega ou retirada?",
        "Se não servir posso trocar ou devolver? Como funciona?"
      ],
      estetica: [
        "Oi! Qual o valor do Botox e se dói muito?",
        "Achei caro, me dá 50% de desconto agora!",
        "Quais horários vocês têm essa semana pro Botox?",
        "Tô grávida de 4 meses, posso fazer Botox?"
      ],
      odontologia: [
        "Queria fazer clareamento, mas morro de medo de dentista...",
        "Qual o valor do clareamento a laser e parcela?",
        "Quais horários vocês têm livres pra avaliação?"
      ],
      imobiliaria: [
        "Quero comprar um apartamento mas tenho receio dos juros e da entrada",
        "Posso usar FGTS? Quero agendar uma visita",
        "Consegue garantir minha aprovação de crédito hoje?"
      ],
      beleza_barbearia: [
        "Quanto tá o corte + finalização?",
        "Tem horário livre amanhã à tarde?",
        "E as mechas com tratamento, quanto fica no Pix?"
      ],
      automotivo: [
        "Quantos dias meu carro fica parado pra vitrificação 9H?",
        "Qual o valor da vitrificação e parcela em quantas vezes?",
        "Quero reservar o box pra essa semana"
      ],
      juridico_contabil: [
        "Preciso de orientação num processo, vocês garantem causa ganha?",
        "Qual o valor da reunião diagnóstica e como agendar?",
        "Quais horários o especialista tem essa semana?"
      ],
      saude_clinicas: [
        "Vocês aceitam convênio ou emitem nota pra reembolso?",
        "Quero marcar uma consulta essa semana",
        "Quanto custa a consulta particular?"
      ],
      fitness_personal: [
        "Nunca fiz pilates e tenho pouco tempo, como funciona?",
        "Quanto custa a aula experimental?",
        "Quais horários têm vaga livre?"
      ],
      servicos_gerais: [
        "Oi! Como funciona o atendimento e qual o valor?",
        "Achei caro, tem condição melhor no Pix?",
        "Quero agendar um horário essa semana"
      ]
    };

    const LEVEL_LABELS = ["0 (Ancoragem)", "1 (Parcelamento)", "2 (Bônus/Valor)", "3 (Piso Pix)"];

    let niches = [];
    let selectedNiche = "cabide_livre";
    let sessionId = "web_" + Math.random().toString(36).slice(2, 10);
    let lastUserSentAt = null;
    let mediaRecorder = null;
    let recordedChunks = [];

    const nicheGrid = document.getElementById("nicheGrid");
    const chatMessages = document.getElementById("chatMessages");
    const quickPrompts = document.getElementById("quickPrompts");
    const msgInput = document.getElementById("msgInput");
    const recordBtn = document.getElementById("recordBtn");
    const statusToast = document.getElementById("statusToast");
    const voiceSelect = document.getElementById("voiceSelect");

    function showTypingBubble(isVoice) {
      const persona = document.getElementById("personaName").value || "Bruna";
      const div = document.createElement("div");
      div.className = "bubble ai";
      div.id = "typingIndicator";
      div.style.color = "#94a3b8";
      div.style.fontStyle = "italic";
      div.textContent = isVoice ? `${persona} está gravando um áudio...` : `${persona} está digitando...`;
      chatMessages.appendChild(div);
      chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    function removeTypingBubble() {
      const el = document.getElementById("typingIndicator");
      if (el) el.remove();
    }

    function computeGapSeconds() {
      const now = Date.now();
      const gap = lastUserSentAt !== null ? Number(((now - lastUserSentAt) / 1000).toFixed(1)) : null;
      lastUserSentAt = now;
      return gap;
    }

    function appendBubble(role, text, metaText = "", audioBase64 = null, audioMime = "audio/mpeg") {
      const div = document.createElement("div");
      div.className = "bubble " + role;
      div.textContent = text;

      if (audioBase64) {
        const audio = document.createElement("audio");
        audio.controls = true;
        audio.src = `data:${audioMime};base64,${audioBase64}`;
        div.appendChild(audio);
        audio.play().catch(() => {});
      }
      if (metaText) {
        const meta = document.createElement("div");
        meta.className = "bubble-meta";
        meta.textContent = metaText;
        div.appendChild(meta);
      }
      chatMessages.appendChild(div);
      chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    function renderQuickPrompts() {
      quickPrompts.innerHTML = "";
      const list = QUICK_BY_NICHE[selectedNiche] || QUICK_BY_NICHE.servicos_gerais;
      list.forEach((q) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip";
        btn.textContent = q;
        btn.onclick = () => {
          msgInput.value = q;
          sendTextTurn(q);
        };
        quickPrompts.appendChild(btn);
      });
    }

    function updateHeader() {
      const info = niches.find((n) => n.slug === selectedNiche);
      const persona = document.getElementById("personaName").value || "Bruna";
      document.getElementById("chatTitle").textContent = `${persona} • ${info ? info.display_name : selectedNiche}`;
      document.getElementById("mNiche").textContent = selectedNiche;
      renderQuickPrompts();
    }

    function renderNiches() {
      nicheGrid.innerHTML = "";
      niches.forEach((n) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "niche-btn" + (n.slug === selectedNiche ? " active" : "");
        btn.innerHTML = `<span class="niche-title">${n.display_name}</span><span class="niche-desc">${n.description_ptbr}</span>`;
        btn.onclick = () => {
          selectedNiche = n.slug;
          sessionId = "web_" + Math.random().toString(36).slice(2, 10);
          renderNiches();
          updateHeader();
          chatMessages.innerHTML = "";
          appendBubble("ai", `Modo "${n.display_name}" ativado! Pode testar como um(a) ${n.customer_term} real por texto ou voz.`);
        };
        nicheGrid.appendChild(btn);
      });
      updateHeader();
    }

    function updateTelemetry(data) {
      document.getElementById("mNiche").textContent = data.niche || selectedNiche;
      document.getElementById("mLatency").textContent = data.latency_ms ? `${data.latency_ms} ms` : "—";
      const st = data.state || {};
      const bh = data.behavioral || {};
      document.getElementById("mArchetype").textContent = bh.personality_archetype || st.buyer_profile || "—";
      document.getElementById("mGap").textContent = bh.last_gap_seconds != null ? `${bh.last_gap_seconds}s` : "1º turno";
      document.getElementById("mPace").textContent = bh.pace_label || "—";
      document.getElementById("mFormality").textContent = bh.formality_score != null ? `${Math.round(bh.formality_score * 100)}%` : "—";
      const hesPct = bh.hesitation_score != null ? Math.round(bh.hesitation_score * 100) : 0;
      const buyPct = bh.buying_readiness_score != null ? Math.round(bh.buying_readiness_score * 100) : 0;
      const trustPct = bh.trust_momentum != null ? Math.round(bh.trust_momentum * 100) : 0;
      document.getElementById("mHesBuy").textContent = `${hesPct}% / ${buyPct}%`;
      document.getElementById("mTrust").textContent = `${trustPct}%`;
      const CLOSING_LABELS = {
        escuta_e_rapport: "Escuta & Rapport (sem insistir)",
        quebra_objecao_sem_pressao: "Acolhimento (sem pressão)",
        resfriamento_pos_convite: "Resfriamento (pausa agenda)",
        gran_finale: "GRAN FINALE (hora de fechar)"
      };
      const closingEl = document.getElementById("mClosing");
      const cWin = bh.closing_window || "escuta_e_rapport";
      closingEl.textContent = (CLOSING_LABELS[cWin] || cWin) + (bh.closing_suppressed ? " • filtro ativo" : "");
      closingEl.className = "metric-val" + (cWin === "gran_finale" ? " ok" : "");
      document.getElementById("mObjection").textContent = st.detected_objection || "nenhuma";
      document.getElementById("mLevel").textContent = LEVEL_LABELS[st.negotiation_level ?? 0] || String(st.negotiation_level);
      document.getElementById("mVoiceSpeed").textContent = `${data.provider_tts || "texto"} (${bh.recommended_tts_speed || 1.0}x)`;
      document.getElementById("mAntiRep").textContent = data.repetition_rewritten ? "Reescrito (variado)" : "Única";
      const guardEl = document.getElementById("mGuard");
      const toolsStr = (data.tools_called && data.tools_called.length) ? data.tools_called.join(",") : "ok";
      if (data.guardrail_blocked) {
        guardEl.textContent = "BLOQUEOU ALUCINAÇÃO";
        guardEl.className = "metric-val warn";
      } else {
        guardEl.textContent = `OK (${toolsStr})`;
        guardEl.className = "metric-val ok";
      }
      document.getElementById("mDirective").textContent =
        (bh.closing_directive ? `[Fechamento] ${bh.closing_directive}\n\n` : "") +
        (bh.mirroring_instruction ? `[Espelhamento] ${bh.mirroring_instruction}\n\n` : "") +
        `[Estratégia] ${st.talker_directive || "—"}`;
    }

    async function sendTextTurn(text) {
      if (!text.trim()) return;
      const wantAudio = document.getElementById("voiceReplyToggle").checked;
      const gapSec = computeGapSeconds();
      appendBubble("user", text);
      msgInput.value = "";
      showTypingBubble(wantAudio);
      try {
        const res = await fetch("/api/v1/sandbox/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            session_id: sessionId,
            message: text,
            niche_slug: selectedNiche,
            business_name: document.getElementById("businessName").value,
            persona_name: document.getElementById("personaName").value,
            custom_instructions: document.getElementById("customInstructions").value,
            voice_id: voiceSelect.value,
            client_gap_seconds: gapSec,
            want_audio: wantAudio
          })
        });
        const data = await res.json();
        removeTypingBubble();
        if (!res.ok) throw new Error(data.detail || "Erro ao consultar o Prontto");
        updateTelemetry(data);
        const meta = `${data.latency_ms} ms • ${data.provider_llm || "groq"}${data.provider_tts ? " • " + data.provider_tts : ""}`;
        appendBubble("ai", data.reply_text, meta, data.audio_base64, data.audio_mime || "audio/mpeg");
      } catch (err) {
        removeTypingBubble();
        appendBubble("ai", "Erro no teste: " + err.message);
      }
    }

    document.getElementById("chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      sendTextTurn(msgInput.value);
    });

    document.getElementById("resetChatBtn").addEventListener("click", () => {
      sessionId = "web_" + Math.random().toString(36).slice(2, 10);
      lastUserSentAt = null;
      chatMessages.innerHTML = "";
      appendBubble("ai", "Nova conversa iniciada! Pode mandar sua primeira mensagem ou áudio.");
    });

    document.getElementById("applyWhatsAppBtn").addEventListener("click", async () => {
      if (!isPanel) {
        window.location.href = "/painel";
        return;
      }
      statusToast.textContent = "Atualizando WhatsApp oficial...";
      try {
        const res = await fetch("/api/v1/tenants/active_whatsapp/niche", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            niche_slug: selectedNiche,
            business_name: document.getElementById("businessName").value,
            persona_name: document.getElementById("personaName").value,
            elevenlabs_voice_id: voiceSelect.value,
            custom_instructions: document.getElementById("customInstructions").value
          })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Erro ao atualizar");
        statusToast.textContent = `Ativo no WhatsApp (+1 555-933-7518): ${data.niche_display_name}!`;
      } catch (err) {
        statusToast.textContent = "Erro: " + err.message;
      }
    });

    recordBtn.addEventListener("click", async () => {
      if (mediaRecorder && mediaRecorder.state === "recording") {
        mediaRecorder.stop();
        recordBtn.classList.remove("recording");
        recordBtn.textContent = "🎤";
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        recordedChunks = [];
        mediaRecorder = new MediaRecorder(stream);
        mediaRecorder.ondataavailable = (e) => { if (e.data.size > 0) recordedChunks.push(e.data); };
        mediaRecorder.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop());
          const blob = new Blob(recordedChunks, { type: mediaRecorder.mimeType || "audio/webm" });
          const reader = new FileReader();
          reader.onloadend = async () => {
            const b64 = String(reader.result).split(",")[1];
            const gapSec = computeGapSeconds();
            appendBubble("user", "🎤 [Áudio enviado para transcrição...]");
            showTypingBubble(true);
            try {
              const res = await fetch("/api/v1/sandbox/audio", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  session_id: sessionId,
                  audio_base64: b64,
                  mime_type: blob.type || "audio/webm",
                  niche_slug: selectedNiche,
                  business_name: document.getElementById("businessName").value,
                  persona_name: document.getElementById("personaName").value,
                  custom_instructions: document.getElementById("customInstructions").value,
                  voice_id: voiceSelect.value,
                  client_gap_seconds: gapSec,
                  want_audio: true
                })
              });
              const data = await res.json();
              removeTypingBubble();
              if (!res.ok) throw new Error(data.detail || "Erro no áudio");
              if (data.transcript) {
                chatMessages.lastElementChild.textContent = "🎤 " + data.transcript;
              }
              updateTelemetry(data);
              const meta = `${data.latency_ms} ms • STT+LLM+TTS (${data.provider_tts || "texto"})`;
              appendBubble("ai", data.reply_text, meta, data.audio_base64, data.audio_mime || "audio/mpeg");
            } catch (err) {
              removeTypingBubble();
              appendBubble("ai", "Erro ao processar áudio: " + err.message);
            }
          };
          reader.readAsDataURL(blob);
        };
        mediaRecorder.start();
        recordBtn.classList.add("recording");
        recordBtn.textContent = "⏹";
      } catch (err) {
        statusToast.textContent = "Permita acesso ao microfone no navegador para testar voz.";
      }
    });

    let onboardingCfg = { embedded_signup_ready: false, meta_app_id: "", embedded_signup_config_id: "" };
    let embeddedSessionData = { waba_id: "", phone_number_id: "" };

    function setActiveTab(tab) {
      const isConnect = tab === "connect";
      document.getElementById("simView").classList.toggle("hidden", isConnect);
      document.getElementById("connectView").classList.toggle("hidden", !isConnect);
      document.getElementById("tabSimBtn").classList.toggle("active", !isConnect);
      document.getElementById("tabConnectBtn").classList.toggle("active", isConnect);
      if (isConnect) loadConnectedTenants();
    }
    document.getElementById("tabSimBtn").onclick = () => setActiveTab("sim");
    document.getElementById("tabConnectBtn").onclick = () => {
      if (isPanel) setActiveTab("connect");
      else window.location.href = "/painel";
    };

    function renderProvisionResult(data) {
      const box = document.getElementById("obStepsBox");
      box.innerHTML = "";
      const steps = data.steps || [];
      steps.forEach((s) => {
        const div = document.createElement("div");
        div.className = "step-item " + (s.ok ? "ok" : "warn");
        div.textContent = (s.ok ? "✅ " : "⚠️ ") + s.detail;
        box.appendChild(div);
      });
      if (data.ok) {
        const banner = document.createElement("div");
        banner.className = "step-item " + (data.ready_to_reply ? "ok" : "warn");
        banner.innerHTML = data.ready_to_reply
          ? `<strong>🎉 Tudo ativo!</strong> O número <strong>${data.display_phone_number}</strong> já está conectado no nicho <strong>${data.niche_display_name}</strong> e pronto para responder com voz e IA!`
          : `<strong>⚡ Número vinculado (${data.display_phone_number || data.phone_number_id})!</strong> O Prontto já está pronto; resolva os avisos da Meta acima para liberar o envio.`;
        box.appendChild(banner);
        if (data.display_phone_number) {
          document.getElementById("headerPhone").textContent = data.display_phone_number;
        }
        loadConnectedTenants();
      } else if (data.error) {
        const errDiv = document.createElement("div");
        errDiv.className = "step-item err";
        errDiv.textContent = "❌ " + data.error;
        box.appendChild(errDiv);
      }
    }

    function updateHeaderActivePhone(tenantsList) {
      const connected = (tenantsList || []).filter((t) => t.whatsapp_phone_number_id);
      const el = document.getElementById("headerPhone");
      if (!el) return;
      if (!connected.length) {
        el.textContent = "Nenhum conectado";
        el.style.color = "#fbbf24";
      } else if (connected.length === 1) {
        el.textContent = connected[0].whatsapp_display_number || connected[0].whatsapp_phone_number_id;
        el.style.color = "var(--text)";
      } else {
        const primary = connected[0].whatsapp_display_number || connected[0].whatsapp_phone_number_id;
        el.textContent = `${primary} (+${connected.length - 1})`;
        el.style.color = "var(--text)";
      }
    }

    function renderDisconnectResult(data) {
      const box = document.getElementById("obStepsBox");
      box.innerHTML = "";
      (data.steps || []).forEach((s) => {
        const div = document.createElement("div");
        div.className = "step-item " + (s.ok ? "ok" : "warn");
        div.textContent = (s.ok ? "✅ " : "⚠️ ") + s.detail;
        box.appendChild(div);
      });
      const banner = document.createElement("div");
      if (data.ok) {
        banner.className = "step-item ok";
        banner.innerHTML = data.tenant_removed
          ? `<strong>🔌 Desconectado e removido!</strong> O negócio <strong>${data.business_name}</strong> foi removido e não responderá mais no WhatsApp.`
          : `<strong>🔌 Desconectado com sucesso!</strong> O número <strong>${data.disconnected_phone || ""}</strong> foi desvinculado de <strong>${data.business_name}</strong>. Você pode reconectar quando quiser.`;
      } else {
        banner.className = "step-item err";
        banner.textContent = "❌ " + (data.detail || data.error || "Não foi possível desconectar.");
      }
      box.appendChild(banner);
    }

    async function loadConnectedTenants() {
      const box = document.getElementById("connectedTenantsList");
      try {
        const res = await fetch("/api/v1/tenants");
        const data = await res.json();
        const list = data.tenants || [];
        updateHeaderActivePhone(list);
        if (!list.length) {
          box.innerHTML = '<div class="step-item">Nenhum número conectado ainda.</div>';
          return;
        }
        box.innerHTML = "";
        list.forEach((t) => {
          const isConnected = Boolean(t.whatsapp_phone_number_id);
          const card = document.createElement("div");
          card.className = "tenant-card";
          const phoneLabel = isConnected
            ? (t.whatsapp_display_number || t.whatsapp_phone_number_id)
            : "Desconectado";
          card.innerHTML = `
            <div class="tenant-card-top">
              <div>
                <strong style="font-size:14px;">${t.business_name}</strong>
                <span class="badge" style="margin-left:8px;">${t.niche_slug}</span>
                <span class="status-pill ${isConnected ? "on" : "off"}">${isConnected ? "🟢 Conectado" : "⚪ Desconectado"}</span>
                <div style="font-size:12px; color:var(--muted); margin-top:3px;">
                  WhatsApp: <strong style="color:${isConnected ? "var(--text)" : "#94a3b8"};">${phoneLabel}</strong> • Atendente: ${t.persona_name}
                </div>
                <div id="health_${t.tenant_id}" style="font-size:11.5px; color:var(--muted); margin-top:4px;"></div>
              </div>
              <div class="tenant-actions">
                ${isConnected ? `
                  <button type="button" class="btn btn-secondary" style="width:auto; padding:7px 12px; font-size:12px;" data-action="health">
                    🔍 Verificar saúde
                  </button>
                  <button type="button" class="btn-danger-outline" data-action="open-disconnect">
                    🔌 Desconectar
                  </button>
                ` : `
                  <button type="button" class="btn btn-secondary" style="width:auto; padding:7px 12px; font-size:12px;" data-action="reconnect">
                    ⚡ Reconectar
                  </button>
                  <button type="button" class="btn-danger-outline" data-action="remove-disconnected">
                    🗑️ Remover
                  </button>
                `}
              </div>
            </div>
            <div class="disconnect-panel hidden" data-panel="disconnect">
              <div style="color:#fecaca; font-weight:700;">Desconectar ${phoneLabel} (${t.business_name})?</div>
              <div style="color:var(--muted);">
                O Prontto para imediatamente de responder este número e cancela a inscrição do webhook na Meta (se nenhum outro número usar a mesma conta).
              </div>
              <label class="disconnect-check">
                <input type="checkbox" data-opt="deregister" />
                <span>Também desregistrar o número da Cloud API da Meta (marque se quiser voltar a usar este chip no app WhatsApp do celular)</span>
              </label>
              <label class="disconnect-check">
                <input type="checkbox" data-opt="remove" />
                <span>Remover também o cadastro desta empresa da lista</span>
              </label>
              <div class="tenant-actions" style="margin-top:2px;">
                <button type="button" class="btn-danger-solid" data-action="confirm-disconnect">Confirmar desconexão</button>
                <button type="button" class="btn btn-secondary" style="width:auto; padding:7px 12px; font-size:12px;" data-action="cancel-disconnect">Cancelar</button>
              </div>
            </div>
          `;

          const healthBtn = card.querySelector('[data-action="health"]');
          if (healthBtn) {
            healthBtn.onclick = async () => {
              const hEl = document.getElementById(`health_${t.tenant_id}`);
              hEl.textContent = "Consultando status ao vivo na Meta...";
              try {
                const hr = await fetch(`/api/v1/whatsapp/tenants/${t.tenant_id}/health`);
                const hd = await hr.json();
                if (hd.ready_to_reply) {
                  hEl.style.color = "#34d399";
                  hEl.textContent = `✅ Saudável e liberado (${hd.display_phone_number} • ${hd.verified_name || "ativo"})`;
                } else {
                  hEl.style.color = "#fbbf24";
                  hEl.textContent = "⚠️ " + ((hd.warnings && hd.warnings.length) ? hd.warnings.join(" | ") : `Status: ${hd.can_send_message}`);
                }
              } catch (e) {
                hEl.style.color = "#f87171";
                hEl.textContent = "Erro ao consultar saúde: " + e.message;
              }
            };
          }

          const openDiscBtn = card.querySelector('[data-action="open-disconnect"]');
          const discPanel = card.querySelector('[data-panel="disconnect"]');
          if (openDiscBtn && discPanel) {
            openDiscBtn.onclick = () => discPanel.classList.toggle("hidden");
            card.querySelector('[data-action="cancel-disconnect"]').onclick = () => discPanel.classList.add("hidden");
            card.querySelector('[data-action="confirm-disconnect"]').onclick = async (ev) => {
              const btn = ev.currentTarget;
              btn.disabled = true;
              btn.textContent = "Desconectando...";
              const deregister = Boolean(discPanel.querySelector('[data-opt="deregister"]').checked);
              const removeTenant = Boolean(discPanel.querySelector('[data-opt="remove"]').checked);
              try {
                const dr = await fetch(`/api/v1/whatsapp/tenants/${t.tenant_id}/disconnect`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({
                    unsubscribe_webhook: true,
                    deregister_cloud_api: deregister,
                    remove_tenant: removeTenant
                  })
                });
                const dd = await dr.json();
                renderDisconnectResult(dd);
                await loadConnectedTenants();
              } catch (e) {
                renderDisconnectResult({ ok: false, error: e.message });
                btn.disabled = false;
                btn.textContent = "Confirmar desconexão";
              }
            };
          }

          const reconnectBtn = card.querySelector('[data-action="reconnect"]');
          if (reconnectBtn) {
            reconnectBtn.onclick = () => {
              document.getElementById("obBusinessName").value = t.business_name || "";
              document.getElementById("obNicheSelect").value = t.niche_slug || selectedNiche;
              document.getElementById("obPersonaName").value = t.persona_name || "Bruna";
              if (t.elevenlabs_voice_id) document.getElementById("obVoiceSelect").value = t.elevenlabs_voice_id;
              document.getElementById("obStoreUrl").value = t.store_url || "";
              document.getElementById("obPhoneInput").focus();
              window.scrollTo({ top: 0, behavior: "smooth" });
            };
          }

          const removeBtn = card.querySelector('[data-action="remove-disconnected"]');
          if (removeBtn) {
            removeBtn.onclick = async () => {
              removeBtn.disabled = true;
              removeBtn.textContent = "Removendo...";
              try {
                const dr = await fetch(`/api/v1/whatsapp/tenants/${t.tenant_id}/disconnect`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ unsubscribe_webhook: false, deregister_cloud_api: false, remove_tenant: true })
                });
                const dd = await dr.json();
                renderDisconnectResult(dd);
                await loadConnectedTenants();
              } catch (e) {
                renderDisconnectResult({ ok: false, error: e.message });
              }
            };
          }

          box.appendChild(card);
        });
      } catch (e) {
        box.innerHTML = `<div class="step-item err">Erro ao carregar tenants: ${e.message}</div>`;
      }
    }
    document.getElementById("refreshTenantsBtn").onclick = loadConnectedTenants;

    document.getElementById("connectNumberBtn").onclick = async () => {
      const phone = document.getElementById("obPhoneInput").value.trim();
      if (!phone) {
        renderProvisionResult({ ok: false, error: "Digite o número do seu WhatsApp com DDD antes de ativar." });
        return;
      }
      const box = document.getElementById("obStepsBox");
      box.innerHTML = '<div class="step-item">⏳ Localizando número na Meta, inscrevendo webhook e ativando IA...</div>';
      try {
        const res = await fetch("/api/v1/whatsapp/connect-number", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            phone_number: phone,
            business_name: document.getElementById("obBusinessName").value,
            niche_slug: document.getElementById("obNicheSelect").value,
            persona_name: document.getElementById("obPersonaName").value,
            elevenlabs_voice_id: document.getElementById("obVoiceSelect").value,
            store_url: document.getElementById("obStoreUrl").value,
            custom_instructions: document.getElementById("obInstructions").value,
            access_token: document.getElementById("obAccessToken").value,
            pin: document.getElementById("obPin").value || "123456"
          })
        });
        const data = await res.json();
        renderProvisionResult(data);
      } catch (err) {
        renderProvisionResult({ ok: false, error: err.message });
      }
    };

    // Listen for official Meta Embedded Signup session info event (phone_number_id + waba_id)
    window.addEventListener("message", (event) => {
      if (event.origin !== "https://www.facebook.com" && event.origin !== "https://web.facebook.com") return;
      try {
        const parsed = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
        if (parsed && parsed.type === "WA_EMBEDDED_SIGNUP" && parsed.data) {
          embeddedSessionData = {
            waba_id: parsed.data.waba_id || "",
            phone_number_id: parsed.data.phone_number_id || ""
          };
        }
      } catch (_) {}
    });

    function ensureFacebookSDK(appId) {
      return new Promise((resolve) => {
        if (window.FB) { resolve(window.FB); return; }
        window.fbAsyncInit = function () {
          window.FB.init({ appId, autoLogAppEvents: true, xfbml: false, version: "v21.0" });
          resolve(window.FB);
        };
        const sc = document.createElement("script");
        sc.src = "https://connect.facebook.net/pt_BR/sdk.js";
        sc.async = true;
        sc.defer = true;
        document.body.appendChild(sc);
      });
    }

    document.getElementById("embeddedSignupBtn").onclick = async () => {
      if (!onboardingCfg.embedded_signup_ready) {
        renderProvisionResult({
          ok: false,
          error:
            "O popup 1-clique da Meta precisa de META_APP_SECRET e META_EMBEDDED_SIGNUP_CONFIG_ID configurados na Fly.io. " +
            "Enquanto isso, digite seu número no campo abaixo e clique em 'Ativar este número automaticamente agora'!"
        });
        return;
      }
      embeddedSessionData = { waba_id: "", phone_number_id: "" };
      const FB = await ensureFacebookSDK(onboardingCfg.meta_app_id);
      FB.login(
        (response) => {
          if (!response.authResponse || !response.authResponse.code) {
            renderProvisionResult({ ok: false, error: "Conexão cancelada antes de autorizar na Meta." });
            return;
          }
          document.getElementById("obStepsBox").innerHTML =
            '<div class="step-item">⏳ Autorização recebida! Configurando webhook, Cloud API e ativando seu atendente...</div>';
          fetch("/api/v1/whatsapp/connect-embedded", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              code: response.authResponse.code,
              waba_id: embeddedSessionData.waba_id,
              phone_number_id: embeddedSessionData.phone_number_id,
              business_name: document.getElementById("obBusinessName").value,
              niche_slug: document.getElementById("obNicheSelect").value,
              persona_name: document.getElementById("obPersonaName").value,
              elevenlabs_voice_id: document.getElementById("obVoiceSelect").value,
              store_url: document.getElementById("obStoreUrl").value,
              custom_instructions: document.getElementById("obInstructions").value
            })
          })
            .then((r) => r.json())
            .then(renderProvisionResult)
            .catch((err) => renderProvisionResult({ ok: false, error: err.message }));
        },
        {
          config_id: onboardingCfg.embedded_signup_config_id,
          response_type: "code",
          override_default_response_type: true,
          extras: { setup: {}, featureType: "", sessionInfoVersion: "3" }
        }
      );
    };

    async function boot() {
      const [nRes, obRes, tRes] = await Promise.all([
        fetch("/api/v1/niches"),
        fetch("/api/v1/whatsapp/onboarding-config").catch(() => null),
        isPanel ? fetch("/api/v1/tenants").catch(() => null) : null
      ]);
      const data = await nRes.json();
      niches = data.niches || [];
      renderNiches();

      const obSel = document.getElementById("obNicheSelect");
      obSel.innerHTML = niches
        .map((n) => `<option value="${n.slug}" ${n.slug === selectedNiche ? "selected" : ""}>${n.display_name}</option>`)
        .join("");

      if (tRes && tRes.ok) {
        const td = await tRes.json();
        updateHeaderActivePhone(td.tenants || []);
      }

      if (obRes && obRes.ok) {
        onboardingCfg = await obRes.json();
        document.getElementById("embeddedHint").textContent = onboardingCfg.embedded_signup_ready
          ? "✅ Popup oficial Meta Embedded Signup pronto — basta clicar acima e confirmar o código SMS no celular!"
          : "ℹ️ Para liberar o popup Meta 1-clique para clientes externos, salve META_APP_SECRET e META_EMBEDDED_SIGNUP_CONFIG_ID. A ativação direta pelo número abaixo já está funcionando!";
      }
    }
    boot();
    if (isPanel) setActiveTab("connect");
  </script>
</body>
</html>
"""
