<script lang="ts">
  let { lang = 'ru', openRequest = 0 }: { lang?: string; openRequest?: number } = $props();
  let activeDoc = $state<number | null>(null);

  const ruDocs = [
    { title: 'Политика конфиденциальности', subtitle: 'Какие данные используются и как они защищаются', sections: [
      ['1. Какие данные обрабатываются', 'При использовании HASSLE NFT могут обрабатываться Telegram ID, имя пользователя и публичные данные профиля, сведения об объявлениях, офферах и сделках, обращения в поддержку, технические журналы, а также публичные адреса подключённых TON-кошельков. Секретные ключи и seed-фразы не запрашиваются и не должны передаваться сервису.'],
      ['2. Для чего нужны данные', 'Данные используются для авторизации через Telegram, работы маркетплейса, отображения объявлений, сопровождения сделок, предотвращения мошенничества, обработки обращений и обеспечения безопасности.'],
      ['3. Передача и инфраструктура', 'Для работы сервиса данные могут обрабатываться инфраструктурными и техническими поставщиками, обеспечивающими хостинг, хранение данных, доставку сообщений и работу блокчейн-интеграций. Публичные блокчейн-транзакции доступны для просмотра в соответствующих сетях.'],
      ['4. Хранение и безопасность', 'Мы применяем технические и организационные меры защиты и ограничиваем доступ к данным по рабочей необходимости. Срок хранения зависит от типа данных, требований безопасности, разрешения споров и применимого законодательства.'],
      ['5. Права пользователя', 'Пользователь может запросить сведения об обработке своих данных, исправление неточностей или удаление данных, если их дальнейшее хранение не требуется по закону или для защиты законных требований. Для этого обратитесь в поддержку HASSLE NFT.'],
      ['6. Изменения политики', 'При существенных изменениях обновлённая редакция публикуется в этом разделе с новой датой и номером версии. Продолжение использования сервиса после публикации изменений регулируется применимым законодательством и необходимыми согласиями пользователя.']
    ]},
    { title: 'Пользовательское соглашение', subtitle: 'Основные условия использования HASSLE NFT', sections: [
      ['1. О сервисе', 'HASSLE NFT предоставляет интерфейс маркетплейса для размещения и поиска предложений о продаже цифровых активов, обмена офферами и сопровождения сделок. Доступность отдельных функций зависит от их фактического запуска и технической доступности.'],
      ['2. Аккаунт и безопасность', 'Пользователь отвечает за безопасность своего Telegram-аккаунта и подключённого кошелька. Запрещено передавать третьим лицам коды входа, seed-фразы и приватные ключи.'],
      ['3. Действия пользователя', 'Пользователь обязуется предоставлять достоверную информацию, иметь законные права на выставляемые активы, соблюдать правила платформы и не использовать сервис для мошенничества, отмывания средств или нарушения прав третьих лиц.'],
      ['4. Сделки и ответственность', 'Создание объявления или оффера само по себе не означает завершение сделки или перевод актива. Условия, статус оплаты и порядок передачи должны быть проверены в интерфейсе сделки. Блокчейн-переводы после подтверждения сети обычно необратимы.'],
      ['5. Ограничение доступа', 'При подозрении на мошенничество, нарушение правил или угрозу безопасности HASSLE NFT может временно ограничить функции аккаунта и запросить информацию, необходимую для проверки.'],
      ['6. Изменения условий', 'Актуальная редакция соглашения доступна в приложении. Вопросы по соглашению можно направить в поддержку.']
    ]},
    { title: 'Правила маркетплейса', subtitle: 'Что разрешено размещать и как вести себя на площадке', sections: [
      ['1. Разрешённые предложения', 'Размещайте только цифровые активы, которыми вы вправе распоряжаться. Описание, характеристики, цена и изображения должны соответствовать фактическому активу.'],
      ['2. Запрещено', 'Запрещены поддельные или украденные активы, фиктивные объявления, фишинг, обман, манипуляции с офферами, спам, незаконный контент и попытки обойти меры безопасности.'],
      ['3. Проверка владения', 'Наличие изображения или записи в объявлении не доказывает владение. Ориентируйтесь на предусмотренную сервисом проверку источника и подтверждения в Telegram или блокчейне.'],
      ['4. Модерация', 'Пользователи могут отправлять жалобы. Платформа вправе скрыть объявление на время проверки, запросить подтверждения и применить ограничения при нарушениях.'],
      ['5. Общение', 'Не просите у других пользователей пароли, коды Telegram, seed-фразы или приватные ключи. Не переходите по подозрительным ссылкам и проверяйте адрес получателя перед подтверждением транзакции.']
    ]},
    { title: 'Платежи и комиссии', subtitle: 'Как читать условия оплаты', sections: [
      ['1. Доступные способы оплаты', 'В интерфейсе могут отображаться Telegram Stars (XTR) и операции в сети TON/GRAM. Доступность конкретного способа определяется экраном оформления сделки. Не считайте способ оплаты доступным, если приложение явно не предлагает его для этой операции.'],
      ['2. Комиссии', 'До подтверждения операции проверяйте итоговую сумму, валюту и отображаемые комиссии. Если комиссия не показана, не предполагайте её размер и запросите уточнение у поддержки.'],
      ['3. Подтверждение платежа', 'Статус платежа считается подтверждённым только после соответствующего подтверждения платёжной системой или блокчейном и обновления статуса сделки в HASSLE NFT. Скриншот или сообщение контрагента не заменяют подтверждение.'],
      ['4. Задержки и ошибки', 'Сетевые задержки, проверки провайдера и технические сбои могут повлиять на отображение статуса. Не отправляйте повторный платёж, пока не проверен статус предыдущей операции.'],
      ['5. Вывод средств', 'Не считайте вывод средств доступным, если соответствующая функция явно не активирована в интерфейсе. Не отправляйте активы на адреса, полученные вне официального сценария сделки.']
    ]},
    { title: 'Возвраты и споры', subtitle: 'Что делать, если сделка пошла не по плану', sections: [
      ['1. Открытие спора', 'Если возникла проблема с оплатой, передачей актива или исполнением условий, используйте доступную функцию спора либо обратитесь в поддержку, указав идентификатор сделки.'],
      ['2. Доказательства', 'Сохраните идентификатор сделки, переписку, ссылки на транзакции и другие относящиеся к делу сведения. Не публикуйте приватные ключи, seed-фразы и коды доступа.'],
      ['3. Рассмотрение', 'Решение принимается после проверки доступных данных и статусов платёжной системы или блокчейна. Срок зависит от сложности случая и доступности подтверждений.'],
      ['4. Возвраты', 'Возврат возможен только в пределах применимых правил, фактического статуса платежа и технических возможностей соответствующего способа оплаты. Подтверждённая блокчейн-транзакция не может быть отменена самой платформой.'],
      ['5. Не обходите спор', 'Не соглашайтесь на повторную оплату или передачу актива вне сделки ради ускорения решения. Сотрудники поддержки не запрашивают seed-фразы и приватные ключи.']
    ]},
    { title: 'Риски цифровых активов', subtitle: 'Важная информация перед покупкой или продажей', sections: [
      ['1. Рыночный риск', 'Стоимость NFT, коллекционных подарков, TON и иных цифровых активов может существенно меняться. Прошлая цена не гарантирует будущую стоимость или возможность перепродажи.'],
      ['2. Блокчейн', 'Транзакции могут быть необратимыми. Ошибка в адресе, сети или параметрах перевода может привести к безвозвратной потере актива. Всегда перепроверяйте данные перед подтверждением в кошельке.'],
      ['3. Кошелёк', 'HASSLE NFT не должен запрашивать seed-фразу или приватный ключ. Подписывайте только те операции, смысл и получателя которых вы понимаете.'],
      ['4. Третьи стороны', 'Работа Telegram, кошельков, блокчейн-сетей и инфраструктурных провайдеров зависит от их собственных правил и доступности. HASSLE NFT не контролирует их работу.'],
      ['5. Самостоятельная оценка', 'Проверяйте происхождение актива, условия сделки и риски самостоятельно. Не инвестируйте средства, потерю которых не можете себе позволить.']
    ]},
    { title: 'Поддержка и контакты', subtitle: 'Куда обращаться за помощью', sections: [
      ['1. Связь с поддержкой', 'Временный официальный контакт поддержки HASSLE NFT: @n0kl1pzz1k. Напишите по вопросам аккаунта, объявлений, офферов, платежей, передачи активов, жалоб и удаления данных. Открыть чат: https://t.me/n0kl1pzz1k.'],
      ['2. Что указать в обращении', 'Кратко опишите проблему и приложите Telegram username, если он нужен для поиска аккаунта, ID объявления или сделки, а также ссылку на публичную транзакцию при наличии. Не отправляйте секреты кошелька и коды входа.'],
      ['3. Будущая поддержка внутри маркета', 'Сейчас обращения обрабатываются через @n0kl1pzz1k. В планах отдельный AI-ассистент поддержки прямо внутри HASSLE NFT: он поможет с навигацией, типовыми вопросами и статусами обращений. Пока ассистент не запущен, используйте указанный контакт.'],
      ['4. Защита от подделок', 'Поддержка никогда не попросит пароль, код входа Telegram, seed-фразу или приватный ключ. Проверяйте username: @n0kl1pzz1k. Не доверяйте аккаунтам с похожими именами.']
    ]}
  ];

  const enDocs = [
    { title: 'Privacy Policy', subtitle: 'How information is used and protected', sections: [
      ['Information processed', 'HASSLE NFT may process Telegram ID, public profile details, listings, offers, deal records, support requests, technical logs and public addresses of connected TON wallets. Secret keys and seed phrases are never required.'],
      ['Purposes', 'Information is used for Telegram authentication, marketplace functionality, deal support, fraud prevention, security and customer support.'],
      ['Providers and blockchain', 'Technical providers may process information to host and operate the service. Public blockchain transactions are visible on their respective networks.'],
      ['Storage and security', 'We apply reasonable technical and organisational safeguards. Retention depends on the data type, security needs, dispute resolution and applicable law.'],
      ['Your rights', 'You may request access, correction or deletion where legally applicable by contacting HASSLE NFT support.'],
      ['Updates', 'Material changes will be published here with an updated version and date.']
    ]},
    { title: 'Terms of Service', subtitle: 'Core terms for using HASSLE NFT', sections: [
      ['Service', 'HASSLE NFT provides a marketplace interface for digital-asset listings, offers and deal workflows. Features are available only when enabled in the app.'],
      ['Account security', 'You are responsible for your Telegram account and connected wallet. Never share login codes, seed phrases or private keys.'],
      ['User obligations', 'Provide accurate information, list only assets you are entitled to transfer, and do not use the service for fraud or unlawful activity.'],
      ['Deals', 'A listing or offer alone does not complete a sale or transfer. Check the deal status and payment instructions in the app. Confirmed blockchain transfers are generally irreversible.'],
      ['Restrictions', 'Access may be restricted where fraud, rule violations or security risks are suspected.'],
      ['Updates', 'The current version is available in the app. Contact support with questions.']
    ]},
    { title: 'Marketplace Rules', subtitle: 'Listing and conduct requirements', sections: [
      ['Accurate listings', 'List only assets you are authorised to transfer. Descriptions, prices and images must match the actual asset.'],
      ['Prohibited activity', 'Fake or stolen assets, phishing, scams, misleading listings, spam and attempts to bypass security are prohibited.'],
      ['Ownership', 'An image or listing is not proof of ownership. Rely on the verification provided by Telegram or the blockchain.'],
      ['Moderation', 'Reports may be reviewed and listings may be restricted during an investigation.'],
      ['Safe communication', 'Never request passwords, Telegram codes, seed phrases or private keys.']
    ]},
    { title: 'Payments and Fees', subtitle: 'Understanding payment terms', sections: [
      ['Payment methods', 'Telegram Stars (XTR) and TON/GRAM may appear where enabled. The checkout screen determines which method is available for a particular deal.'],
      ['Fees', 'Review the total amount, currency and any displayed fees before confirming. Do not assume a fee amount if none is shown.'],
      ['Confirmation', 'A payment is confirmed only after the payment provider or blockchain confirms it and the deal status is updated. Screenshots are not proof of payment.'],
      ['Delays', 'Network or provider delays may affect status updates. Do not pay twice before checking the previous transaction.'],
      ['Withdrawals', 'Do not assume withdrawals are available unless the feature is explicitly enabled in the app.']
    ]},
    { title: 'Refunds and Disputes', subtitle: 'When a deal does not go as expected', sections: [
      ['Opening a dispute', 'Use the dispute feature where available or contact support with the deal ID.'],
      ['Evidence', 'Keep deal IDs, correspondence and transaction links. Never share wallet secrets.'],
      ['Review', 'Cases are reviewed using available records and provider or blockchain status. Timing depends on the case.'],
      ['Refunds', 'Refunds depend on applicable rules, payment status and technical capabilities. Confirmed blockchain transfers cannot be reversed by the platform.'],
      ['Stay in-app', 'Do not make additional payments or transfers outside the deal flow to speed up a resolution.']
    ]},
    { title: 'Digital Asset Risks', subtitle: 'Read before buying or selling', sections: [
      ['Market risk', 'Digital-asset prices can change substantially. Past prices do not guarantee future value or liquidity.'],
      ['Blockchain risk', 'Transfers may be irreversible. Verify the address, network and amount before signing.'],
      ['Wallet security', 'HASSLE NFT should never ask for a seed phrase or private key. Sign only transactions you understand.'],
      ['Third parties', 'Telegram, wallets, blockchain networks and infrastructure providers operate independently and may be unavailable.'],
      ['Independent assessment', 'Verify the asset and deal terms yourself and never risk funds you cannot afford to lose.']
    ]},
    { title: 'Support and Contacts', subtitle: 'How to get help', sections: [
      ['Contact support', 'The current official HASSLE NFT support contact is @n0kl1pzz1k: https://t.me/n0kl1pzz1k. Contact us about accounts, listings, offers, payments, asset delivery, reports or data requests.'],
      ['What to include', 'Briefly describe the issue and include your Telegram username if needed, the listing or deal ID and a public transaction link if available. Never send wallet secrets or login codes.'],
      ['Future in-app assistant', 'An AI support assistant inside the marketplace is planned for a future release. It is not available yet. Until then, use @n0kl1pzz1k as the support contact.'],
      ['Security', 'Support will never ask for your password, Telegram login code, seed phrase or private key. Check the exact username and beware of impersonators.']
    ]}
  ];

  let docs = $derived(lang === 'ru' ? ruDocs : enDocs);

  $effect(() => {
    if (openRequest > 0 && openRequest <= docs.length) activeDoc = openRequest - 1;
  });
</script>

<footer class="legal-footer">
  <div class="legal-brand"><div class="legal-brand-mark"><img src="/brand/hassle-mark.webp" alt="HASSLE NFT logo" /><span>HASSLE NFT</span></div><small>Telegram NFT Gift Marketplace · n0kl1pzz1k</small></div>
  <div class="legal-links">
    {#each docs as doc, i}
      <button type="button" onclick={() => activeDoc = i}>{doc.title}<span>↗</span></button>
    {/each}
  </div>
  <div class="legal-bottom"><span>© 2026 HASSLE NFT</span><span>{lang === 'ru' ? 'Документы и правила платформы' : 'Platform policies and information'}</span></div>
</footer>

{#if activeDoc !== null}
  <div class="legal-backdrop" role="presentation" onclick={(event) => { if (event.target === event.currentTarget) activeDoc = null; }}>
    <div class="legal-dialog" role="dialog" aria-modal="true" aria-labelledby="legal-title" tabindex="-1">
      <header class="legal-dialog-head">
        <div><span class="legal-eyebrow"><img src="/brand/hassle-mark.webp" alt="" /> HASSLE NFT · LEGAL</span><h2 id="legal-title">{docs[activeDoc].title}</h2><p>{docs[activeDoc].subtitle}</p></div>
        <button class="legal-close" type="button" aria-label={lang === 'ru' ? 'Закрыть' : 'Close'} onclick={() => activeDoc = null}>×</button>
      </header>
      <div class="legal-content">
        {#each docs[activeDoc].sections as section}
          <article><h3>{section[0]}</h3><p>{section[1]}</p></article>
        {/each}
      </div>
      <div class="legal-dialog-foot"><span>{lang === 'ru' ? 'Редакция 1.0 · 30 ноября 2026' : 'Version 1.0 · 30 November 2026'}</span><button type="button" onclick={() => activeDoc = null}>{lang === 'ru' ? 'Понятно' : 'Done'}</button></div>
    </div>
  </div>
{/if}

<style>
  .legal-footer{margin:28px 0 104px;padding:18px 16px 14px;border:1px solid rgba(143,174,220,.10);border-radius:18px;background:rgba(14,25,42,.58);color:var(--text-primary,#f4f7ff)}
  .legal-brand{display:flex;flex-direction:column;gap:6px;padding-bottom:13px;border-bottom:1px solid rgba(143,174,220,.10)}
  .legal-brand-mark{display:flex;align-items:center;gap:9px}.legal-brand-mark img{width:23px;height:23px;object-fit:contain;border-radius:7px}.legal-brand-mark span{font-size:13px;font-weight:800;letter-spacing:.12em}.legal-brand small,.legal-bottom{color:var(--text-muted,#8998ad);font-size:10px}
  .legal-links{display:grid;grid-template-columns:1fr 1fr;gap:2px 16px;padding:13px 0}
  .legal-links button{display:flex;align-items:center;justify-content:space-between;gap:8px;min-width:0;padding:10px 0;border:0;background:transparent;color:var(--text-secondary,#c0cbe0);font:inherit;font-size:12px;text-align:left;cursor:pointer}
  .legal-links button span{color:#6d91cb;font-size:15px}.legal-links button:active{color:#fff}
  .legal-bottom{display:flex;justify-content:space-between;gap:10px;padding-top:13px;border-top:1px solid rgba(143,174,220,.12)}
  .legal-backdrop{position:fixed;z-index:10000;inset:0;display:flex;align-items:center;justify-content:center;padding:18px;background:rgba(3,8,17,.54);backdrop-filter:blur(5px);-webkit-backdrop-filter:blur(5px)}
  .legal-dialog{display:flex;flex-direction:column;width:min(100%,540px);max-height:min(78dvh,680px);overflow:hidden;border:1px solid rgba(139,171,220,.22);border-radius:19px;background:#0d1728;color:#f2f6ff;box-shadow:0 14px 48px rgba(0,0,0,.30);animation:legal-rise .22s ease-out}
  .legal-dialog-head{position:relative;padding:17px 18px 14px;border-bottom:1px solid rgba(143,174,220,.10)}
  .legal-eyebrow{display:flex;align-items:center;gap:6px;font-size:8px;font-weight:750;letter-spacing:.16em;color:#83a9e7}.legal-eyebrow img{width:15px;height:15px;object-fit:contain;border-radius:4px}.legal-dialog-head h2{max-width:85%;margin:8px 0 5px;font-size:18px;line-height:1.2;font-weight:780}.legal-dialog-head p{margin:0;color:#9eacc1;font-size:12px}
  .legal-close{position:absolute;top:17px;right:17px;width:36px;height:36px;border:1px solid rgba(143,174,220,.17);border-radius:50%;background:rgba(255,255,255,.05);color:#eaf1ff;font-size:24px;cursor:pointer}
  .legal-content{overflow:auto;padding:2px 18px 18px;overscroll-behavior:contain}.legal-content article{padding-top:14px}.legal-content h3{margin:0 0 6px;font-size:12px;font-weight:750;color:#e7efff}.legal-content p{margin:0;color:#aebbd0;font-size:11px;line-height:1.6;overflow-wrap:anywhere}
  .legal-dialog-foot{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 16px calc(10px + env(safe-area-inset-bottom));border-top:1px solid rgba(143,174,220,.10);background:#0d1728}.legal-dialog-foot span{font-size:9px;color:#8292aa}.legal-dialog-foot button{padding:8px 15px;border:0;border-radius:12px;background:#316fd0;color:white;font-size:12px;font-weight:750}
  @keyframes legal-rise{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:translateY(0)}}
  @media(max-width:420px){.legal-links{grid-template-columns:1fr}.legal-footer{padding:16px 14px}.legal-backdrop{padding:14px}.legal-dialog{max-height:76dvh}.legal-dialog-head h2{font-size:17px}}
  @media(prefers-reduced-motion:reduce){.legal-dialog{animation:none}}
</style>
