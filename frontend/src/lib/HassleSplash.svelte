<script lang="ts">
  import GramToken from './GramToken.svelte';

  export let lang: 'ru' | 'en' = 'ru';
</script>

<section class="hassle-boot" role="status" aria-live="polite" aria-label="HASSLE NFT loading">
  <div class="boot-stage" aria-hidden="true">
    <div class="boot-coin-shadow"></div>
    <div class="boot-coin">
      <div class="boot-coin-side"></div>
      <div class="boot-coin-face boot-coin-front">
        <GramToken size={128} class="boot-gram-mark" title="GRAM" />
      </div>
      <div class="boot-coin-face boot-coin-back">
        <GramToken size={128} class="boot-gram-mark" title="GRAM" />
      </div>
    </div>
  </div>

  <div class="boot-brand">
    <div class="boot-wordmark">HASSLE <span>NFT</span></div>
    <div class="boot-tagline">Digital collectibles</div>
  </div>

  <div class="boot-loading">
    <div class="boot-loading-track"><i></i></div>
    <small>{lang === 'ru' ? 'Загружаем маркетплейс' : 'Loading marketplace'}</small>
  </div>
</section>

<style>
  .hassle-boot {
    position:fixed;
    inset:0;
    z-index:1000;
    display:grid;
    place-items:center;
    overflow:hidden;
    padding:24px;
    background:#0e1012;
    color:#edf0f2;
    isolation:isolate;
  }
  .boot-stage {
    position:relative;
    display:grid;
    place-items:center;
    width:min(76vw,320px);
    height:min(76vw,320px);
    perspective:900px;
  }
  .boot-coin-shadow {
    position:absolute;
    left:22%;
    right:22%;
    bottom:12%;
    height:12%;
    border-radius:50%;
    background:rgba(0,0,0,.42);
    filter:blur(14px);
  }
  .boot-coin {
    position:relative;
    width:62%;
    aspect-ratio:1;
    border-radius:50%;
    transform-style:preserve-3d;
    animation:boot-coin-turn 10s cubic-bezier(.45,.04,.55,.96) infinite;
  }
  .boot-coin-side {
    position:absolute;
    inset:0;
    border:1px solid rgba(235,240,243,.34);
    border-radius:50%;
    background:linear-gradient(145deg,#d9e0e3 0%,#8c979d 38%,#3b444a 72%,#aeb8bd 100%);
    transform:translateZ(-6px) scale(.99);
  }
  .boot-coin-face {
    position:absolute;
    inset:0;
    display:grid;
    place-items:center;
    overflow:hidden;
    border:1px solid rgba(230,241,247,.7);
    border-radius:50%;
    background:linear-gradient(145deg,#30a1f5 0%,#147fc7 58%,#0863a7 100%);
    backface-visibility:hidden;
  }
  :global(.boot-gram-mark) {
    display:block;
    width:62%;
    height:62%;
  }
  .boot-coin-back {
    transform:rotateY(180deg) translateZ(6px);
  }
  .boot-brand {
    position:absolute;
    top:calc(50% + min(35vw,158px));
    text-align:center;
    transform:translateY(-8px);
  }
  .boot-wordmark {
    color:#edf0f2;
    font:600 clamp(21px,5vw,27px)/1 Manrope,ui-sans-serif,system-ui,sans-serif;
    letter-spacing:.02em;
  }
  .boot-wordmark span {
    margin-left:4px;
    color:#b7c0c5;
    font-weight:500;
  }
  .boot-tagline {
    margin-top:8px;
    color:#929da3;
    font:400 11px/1.3 Manrope,ui-sans-serif,system-ui,sans-serif;
  }
  .boot-loading {
    position:absolute;
    bottom:max(40px,calc(env(safe-area-inset-bottom) + 28px));
    width:min(220px,62vw);
    text-align:center;
  }
  .boot-loading-track {
    height:2px;
    overflow:hidden;
    border-radius:2px;
    background:rgba(237,240,242,.14);
  }
  .boot-loading-track i {
    display:block;
    width:34%;
    height:100%;
    border-radius:2px;
    background:#c5d6de;
    animation:boot-progress 1.8s ease-in-out infinite;
  }
  .boot-loading small {
    display:block;
    margin-top:12px;
    color:#b7c0c5;
    font:400 11px/1.3 Manrope,ui-sans-serif,system-ui,sans-serif;
    letter-spacing:0;
  }
  @keyframes boot-coin-turn {
    0%,100% { transform:rotateY(-18deg) rotateX(10deg); }
    50% { transform:rotateY(342deg) rotateX(10deg); }
  }
  @keyframes boot-progress {
    0% { transform:translateX(-110%); }
    100% { transform:translateX(320%); }
  }
  @media(prefers-reduced-motion:reduce) {
    .boot-coin,.boot-loading-track i { animation:none; }
    .boot-coin { transform:rotateY(-18deg) rotateX(10deg); }
  }
</style>
