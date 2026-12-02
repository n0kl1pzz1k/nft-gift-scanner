<script lang="ts">
  import { fade } from 'svelte/transition';
  import GramToken from './GramToken.svelte';

  type AssetOrder = {
    id: string;
    title: string;
    image_url?: string;
    asset_traits_json?: string;
    asset_type?: 'gift' | 'username' | 'number' | 'collectible' | null;
    owner: string;
    price: string | number;
    currency: 'TON' | 'XTR';
    note?: string;
  };
  type Props = {
    order: AssetOrder;
    favorite: boolean;
    lang: 'ru' | 'en';
    sellerProfileId: string | null;
    onSeller: () => void;
    onFavorite: () => void;
    onOffer: () => void;
    onOpen: () => void;
    canOffer: boolean;
    isMine: boolean;
    onManage: () => void;
    backgroundColor: 'midnight'|'violet'|'blue'|'emerald'|'rose'|'gold';
  };
  let { order, favorite, lang, sellerProfileId, onSeller, onFavorite, onOffer, onOpen, canOffer, isMine, onManage, backgroundColor }: Props = $props();
  let failedImageUrl = $state('');

  function assetType(order: AssetOrder): 'gift' | 'username' | 'number' | 'collectible' | 'unknown' {
    return order.asset_type === 'gift' || order.asset_type === 'username' || order.asset_type === 'number' || order.asset_type === 'collectible'
      ? order.asset_type
      : 'unknown';
  }
  function collectibleTraits(): { key:string; name:string; rarity?:number; tier?:string; colors?:{center?:string;edge?:string} }[] {
    try {
      const data = JSON.parse(order.asset_traits_json || '{}');
      return ['model','symbol','backdrop'].flatMap(key => {
        const trait = data?.[key];
        if (!trait || typeof trait.name !== 'string') return [];
        return [{ key, name: trait.name, rarity: typeof trait.rarity_percent === 'number' ? trait.rarity_percent : undefined, tier: typeof trait.rarity_tier === 'string' ? trait.rarity_tier : undefined, colors: trait.colors && typeof trait.colors === 'object' ? trait.colors : undefined }];
      });
    } catch { return []; }
  }
  const traits = $derived(collectibleTraits());
  const kind = $derived(assetType(order));
  const typeLabel = $derived(kind === 'number'
    ? (lang === 'ru' ? 'Номер 888' : 'Anonymous number')
    : kind === 'username' ? 'Username'
      : kind === 'collectible' ? (lang === 'ru' ? 'TON NFT' : 'TON NFT')
        : kind === 'unknown' ? (lang === 'ru' ? 'Актив' : 'Asset')
          : (lang === 'ru' ? 'NFT-подарок' : 'NFT Gift'));
</script>

<article class="asset-card" in:fade={{ duration: 160 }}>
  <div class={'asset-art asset-art-' + kind} style={`background-color: ${({midnight:'#171c24',violet:'#39245d',blue:'#173b62',emerald:'#164a3d',rose:'#5a293d',gold:'#59451d'})[backgroundColor]}`}>
    {#if kind === 'username'}
      <img class="asset-brand-art" src="/brand/hassle-mark.webp" alt=""/><span class="asset-at">@</span><strong>{order.title.replace(/^@/, '')}</strong><small>TELEGRAM USERNAME</small>
    {:else if kind === 'number'}
      <img class="asset-brand-art" src="/brand/hassle-mark.webp" alt=""/><span class="asset-number">{order.title.replace(/[^0-9+]/g, '') || '888'}</span><small>ANONYMOUS NUMBER</small>
    {:else if kind === 'gift'}
      {#if order.image_url && failedImageUrl !== order.image_url}<img class="asset-gift-image" src={order.image_url} alt={order.title} loading="lazy" onerror={()=>failedImageUrl=order.image_url || ''} />{:else}<div class="asset-preview-placeholder"><svg class="asset-placeholder-icon" viewBox="0 0 64 64" fill="none" aria-hidden="true"><path d="M10 27h44v29H10zM7 19h50v10H7zM32 19v37M32 19c-12 0-18-3-18-9 0-4 3-6 7-6 7 0 11 8 11 15Zm0 0c12 0 18-3 18-9 0-4-3-6-7-6-7 0-11 8-11 15Z" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round"/></svg><small>{lang === 'ru' ? 'Ожидается изображение подарка' : 'Gift artwork pending'}</small></div>{/if}
    {:else}
      <div class="asset-preview-placeholder"><svg class="asset-placeholder-icon" viewBox="0 0 64 64" fill="none" aria-hidden="true"><path d="m32 5 24 27-24 27L8 32 32 5Z" stroke="currentColor" stroke-width="2.5" stroke-linejoin="round"/><path d="m32 5 0 54M8 32h48" stroke="currentColor" stroke-width="1.5" opacity=".55"/></svg><small>{lang === 'ru' ? 'Подтверждённый актив' : 'Verified asset'}</small></div>
    {/if}
    <span class="asset-type-pill">{typeLabel}</span>
    <button class={'asset-favorite ' + (favorite ? 'is-favorite' : '')} onclick={onFavorite} aria-label={lang === 'ru' ? (favorite ? 'Убрать из избранного' : 'Добавить в избранное') : (favorite ? 'Remove from favorites' : 'Add to favorites')}>{#if favorite}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.2 8.8c0 4.1-8.2 10-8.2 10s-8.2-5.9-8.2-10a4.1 4.1 0 0 1 8.2-1.3 4.1 4.1 0 0 1 8.2 1.3Z"/></svg>{:else}<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.2 8.8c0 4.1-8.2 10-8.2 10s-8.2-5.9-8.2-10a4.1 4.1 0 0 1 8.2-1.3 4.1 4.1 0 0 1 8.2 1.3Z"/></svg>{/if}</button>
  </div>
  <div class="asset-card-content">
    <div class="asset-title-row"><button class="asset-title-button" onclick={onOpen}>{order.title}</button><span class="asset-id">#{order.id.slice(-5)}</span></div>
    <p class="asset-owner">{#if sellerProfileId}<button class="asset-seller-link" onclick={onSeller}>{order.owner}</button>{:else}{order.owner}{/if}{order.note ? ' · ' + order.note : ''}</p>
    {#if traits.length}
      <div class="asset-card-traits" aria-label={lang==='ru'?'Характеристики NFT':'NFT traits'}>
        {#each traits as trait (trait.key)}
          <span class="asset-card-trait">{#if trait.key==='backdrop' && trait.colors?.center}<i class="asset-card-trait-swatch" style={'background:linear-gradient(135deg,'+trait.colors.center+','+(trait.colors.edge||trait.colors.center)+')'}></i>{/if}<small>{trait.key==='model'?'MODEL':trait.key==='symbol'?'SYMBOL':'BACKDROP'}</small><b>{trait.name}</b>{#if trait.tier}<em>{trait.tier.toUpperCase()}</em>{:else if trait.rarity!==undefined}<em>{trait.rarity}%</em>{/if}</span>
        {/each}
      </div>
    {/if}
    <div class="asset-card-footer">
      <div><small>{lang === 'ru' ? 'Цена' : 'Price'}</small><strong>{order.price} {#if order.currency === 'XTR'}<span>Stars</span>{:else}<span class="asset-gram-price"><GramToken size={16}/> GRAM</span>{/if}</strong></div>
      {#if isMine}
        <button class="asset-offer-button" onclick={onManage}>{lang === 'ru' ? 'Управлять' : 'Manage listing'}</button>
      {:else}
        <div class="asset-card-actions">
          <button class="asset-details-button" type="button" onclick={onOpen}>{lang==='ru'?'Подробнее':'Details'}</button>
          <button class="asset-offer-button" onclick={onOffer} disabled={!canOffer} title={!canOffer ? (lang === 'ru' ? 'Войди через Telegram, чтобы отправить оффер' : 'Sign in with Telegram to make an offer') : undefined}>{canOffer ? (lang === 'ru' ? 'Оффер' : 'Offer') : (lang === 'ru' ? 'Войти' : 'Sign in')}</button>
        </div>
      {/if}
    </div>
  </div>
</article>
