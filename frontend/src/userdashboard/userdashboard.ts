import { CommonModule } from '@angular/common';
import { Component, HostListener, OnDestroy, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import {
  AuthServ,
  AuthUser,
  ScraperInfo,
  ScraperMarketplace,
  ScraperProduct,
  WishlistItem
} from '../auth-serv';
import { ThemeToggle } from '../app/theme-toggle';

interface ScraperResultGroup {
  scraper: ScraperInfo;
  products: ScraperProduct[];
}

interface ScraperErrorGroup {
  scraper: ScraperInfo;
  message: string;
}

interface NormalizedReview {
  author: string;
  rating: number | null;
  title: string;
  text: string;
  date: string;
  images: string[];
}

interface DetailEntry {
  key: string;
  label: string;
  kind: 'text' | 'url' | 'image' | 'list';
  value: unknown;
}

interface DetailSection {
  id: string;
  title: string;
  entries: DetailEntry[];
}

@Component({
  selector: 'app-user-dashboard',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink, ThemeToggle],
  templateUrl: './userdashboard.html'
})
export class UserDashboard implements OnInit, OnDestroy {
  user: AuthUser | null = null;
  loading = true;
  errorMessage = '';

  scrapers: ScraperInfo[] = [];
  scrapersLoading = false;
  scrapersError = '';
  selectedScraperIds: string[] = [];

  keyword = '';
  category = 'auto';
  categoryOptions = [
    { value: 'auto', label: 'Auto Detect' },
    { value: 'mobiles', label: 'Mobiles' },
    { value: 'laptops', label: 'Laptops' },
    { value: 'electronics', label: 'Electronics' },
    { value: 'home_appliances', label: 'Home Appliances' },
    { value: 'groceries', label: 'Groceries' },
    { value: 'beauty_personal_care', label: 'Beauty & Personal Care' },
    { value: 'general', label: 'General / Other' }
  ];
  lastKeyword = '';
  lastCategoryLabel = '';
  readonly missingLogos = new Set<string>();
  searchedMarketplaces: ScraperMarketplace[] = [];
  searching = false;
  hasSearched = false;
  searchError = '';
  resultGroups: ScraperResultGroup[] = [];
  emptyScrapers: ScraperInfo[] = [];
  errorGroups: ScraperErrorGroup[] = [];
  scraperStatuses: Record<string, string> = {};
  scraperDurations: Record<string, number> = {};
  selectedProduct: ScraperProduct | null = null;
  selectedScraperName = '';
  selectedProductSections: DetailSection[] = [];
  selectedReviews: NormalizedReview[] = [];
  reviewGalleryIndex: Record<number, number> = {};
  lightboxImage = '';
  stock = 'all';
  draftStock = 'all';
  order = 'default';
  draftOrder = 'default';
  comparisonKey = '';
  filtersOpen = false;
  filtersError = '';
  filterPlatform = 'all';
  filterBrand = 'all';
  filterCategory = 'all';
  filterMinPrice: number | null = null;
  filterMaxPrice: number | null = null;
  targetBudget: number | null = null;
  filterDraftCategory = 'auto';
  filterDraftScraperIds: string[] = [];
  filterDraftPlatform = 'all';
  filterDraftBrand = 'all';
  filterDraftCategoryValue = 'all';
  filterDraftMinPrice: number | null = null;
  filterDraftMaxPrice: number | null = null;
  filterDraftTargetBudget: number | null = null;
  wishlistItems: WishlistItem[] = [];
  wishlistOpen = false;
  viewMode: 'dashboard' | 'wishlist' = 'dashboard';
  wishlistLoading = false;
  wishlistError = '';
  private wishlistBusyKeys = new Set<string>();
  private bodyOverflowBeforeModal = '';

  constructor(
    private auth: AuthServ,
    private router: Router,
    private route: ActivatedRoute
  ) {}

  ngOnInit(): void {
    this.loadAccount();
  }

  ngOnDestroy(): void {
    this.restoreBodyScroll();
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (this.lightboxImage) {
      this.closeLightbox();
      return;
    }
    if (this.filtersOpen) {
      this.closeFilters();
      return;
    }
    if (this.selectedProduct) {
      this.clearSelectedProduct();
    }
  }

  loadAccount(): void {
    this.loading = true;
    this.errorMessage = '';

    this.auth.getMe().subscribe({
      next: (user) => {
        if (user.role === 'admin') {
          void this.router.navigate(['/admin']);
          return;
        }

        this.user = user;
        this.auth.saveUser(user);
        this.loading = false;
        this.loadScrapers();
        this.loadWishlist();
      },
      error: (error) => {
        this.loading = false;

        if (error.status === 401) {
          this.auth.clearSession();
          void this.router.navigate(['/auth']);
          return;
        }

        this.errorMessage =
          'Unable to load your account right now. Please try again.';
      }
    });
  }

  loadScrapers(): void {
    this.scrapersLoading = true;
    this.scrapersError = '';

    this.auth.getScrapers().subscribe({
      next: (response) => {
        this.scrapers = response.scrapers.filter(
          (scraper) => scraper.enabled
        );
        this.selectedScraperIds = this.scrapers.map((scraper) => scraper.id);
        this.filterDraftScraperIds = [...this.selectedScraperIds];
        this.scrapersLoading = false;
      },
      error: (error) => {
        this.scrapersLoading = false;
        this.scrapers = [];
        this.selectedScraperIds = [];
        this.scrapersError = this.apiErrorMessage(
          error,
          'Unable to load the available scrapers.'
        );
      }
    });
  }

  loadWishlist(): void {
    this.wishlistLoading = true;
    this.wishlistError = '';

    this.auth.getWishlist().subscribe({
      next: (response) => {
        this.wishlistItems = response.items;
        this.auth.writeLocalWishlist(
          response.items.map((item) => this.wishlistLocalEntry(item))
        );
        this.wishlistLoading = false;
      },
      error: (error) => {
        this.auth.writeLocalWishlist(this.auth.readLocalWishlist());
        this.wishlistLoading = false;
        this.wishlistError = this.apiErrorMessage(
          error,
          'Unable to load your wishlist.'
        );
      }
    });
  }

  private wishlistLocalEntry(item: WishlistItem): Record<string, unknown> {
    return {
      product_key: item.product_key,
      item_key: item.item_key,
      title: item.title,
      product_url: item.product_url,
      image: item.image,
      platform: item.platform,
      price_text: item.price_text,
      product_data: item.product_data,
      created_at: item.created_at
    };
  }

  toggleDraftScraper(scraperId: string, event: Event): void {
    const checked = (event.target as HTMLInputElement).checked;

    if (checked && !this.filterDraftScraperIds.includes(scraperId)) {
      this.filterDraftScraperIds = [...this.filterDraftScraperIds, scraperId];
      return;
    }

    if (!checked) {
      this.filterDraftScraperIds = this.filterDraftScraperIds.filter(
        (id) => id !== scraperId
      );
    }
  }

  isDraftScraperSelected(scraperId: string): boolean {
    return this.filterDraftScraperIds.includes(scraperId);
  }

  get allDraftScrapersSelected(): boolean {
    return (
      this.scrapers.length > 0 &&
      this.filterDraftScraperIds.length === this.scrapers.length
    );
  }

  selectAllDraftScrapers(): void {
    this.filterDraftScraperIds = this.scrapers.map((scraper) => scraper.id);
  }

  clearDraftScrapers(): void {
    this.filterDraftScraperIds = [];
  }

  search(): void {
    if (this.searching) {
      return;
    }

    const keyword = this.keyword.trim();
    this.searchError = '';

    if (!keyword) {
      this.searchError = 'Enter a product keyword.';
      return;
    }

    if (this.selectedScraperIds.length === 0) {
      this.searchError = 'Select at least one scraper.';
      return;
    }

    this.searching = true;
    this.hasSearched = true;
    this.comparisonKey = '';
    this.lastKeyword = keyword;
    this.lastCategoryLabel = this.categoryOptions.find(
      (option) => option.value === this.category
    )?.label ?? 'Auto Detect';
    this.resultGroups = [];
    this.emptyScrapers = [];
    this.errorGroups = [];
    this.scraperStatuses = {};
    this.scraperDurations = {};
    this.searchedMarketplaces = [];
    this.filtersOpen = false;
    this.clearSelectedProduct();

    this.auth.searchScrapers(keyword, this.selectedScraperIds, this.category).subscribe({
      next: (response) => {
        const selectedScrapers = this.selectedScraperIds
          .map((id) => this.scrapers.find((scraper) => scraper.id === id))
          .filter((scraper): scraper is ScraperInfo => Boolean(scraper));
        const marketplaces: ScraperInfo[] = response.marketplaces?.length
          ? response.marketplaces.map((marketplace) => ({
              id: marketplace.id,
              name: marketplace.name,
              enabled: true,
              available: true,
              cache_days: selectedScrapers.find(s => s.id === marketplace.id)?.cache_days ?? 0
            }))
          : selectedScrapers;

        this.searchedMarketplaces = response.marketplaces ?? [];
        this.lastCategoryLabel = response.category_label ?? this.lastCategoryLabel;
        this.scraperStatuses = { ...(response.statuses ?? {}) };
        this.scraperDurations = { ...(response.durations ?? {}) };
        this.resultGroups = marketplaces
          .map((scraper) => ({
            scraper,
            products: response.results?.[scraper.id] ?? []
          }))
          .filter((group) => group.products.length > 0);

        this.errorGroups = [];
        this.emptyScrapers = [];

        for (const scraper of marketplaces) {
          const status = this.scraperStatuses[scraper.id] ?? '';
          const products = response.results?.[scraper.id] ?? [];
          const error = response.errors?.[scraper.id] ?? '';
          const failed = this.isFailedStatus(status);

          if (failed || (error && status !== 'partial')) {
            this.errorGroups.push({
              scraper,
              message: error || this.statusMessage(status)
            });
            continue;
          }

          if (error && status === 'partial') {
            this.errorGroups.push({ scraper, message: error });
          }

          if (products.length === 0) {
            this.emptyScrapers.push(scraper);
          }
        }

        this.searching = false;
      },
      error: (error) => {
        this.searching = false;
        this.searchError = this.apiErrorMessage(
          error,
          'Unable to search the selected scrapers. Please try again.'
        );
      }
    });
  }

  get totalProducts(): number {
    return this.filteredResultGroups.reduce(
      (total, group) => total + group.products.length,
      0
    );
  }

  get filterPlatformOptions(): Array<{ id: string; name: string }> {
    const seen = new Set<string>();
    return this.resultGroups
      .map((group) => ({
        id: group.scraper.id,
        name: group.scraper.name
      }))
      .filter((option) => {
        if (seen.has(option.id)) {
          return false;
        }
        seen.add(option.id);
        return true;
      });
  }

  get filterBrandOptions(): string[] {
    return this.collectProductValues((product) => this.productBrand(product));
  }

  get filterCategoryOptions(): string[] {
    return this.collectProductValues((product) => this.productCategory(product));
  }

  get activeFilterCount(): number {
    let count = Number(this.stock !== 'all') + Number(this.order !== 'default');
    if (this.category !== 'auto') {
      count += 1;
    }
    if (
      this.scrapers.length > 0 &&
      this.selectedScraperIds.length !== this.scrapers.length
    ) {
      count += 1;
    }
    if (this.filterPlatform !== 'all') {
      count += 1;
    }
    if (this.filterBrand !== 'all') {
      count += 1;
    }
    if (this.filterCategory !== 'all') {
      count += 1;
    }
    if (this.filterMinPrice !== null) {
      count += 1;
    }
    if (this.filterMaxPrice !== null) {
      count += 1;
    }
    if (this.targetBudget !== null) {
      count += 1;
    }
    return count;
  }

  get activeCategoryLabel(): string {
    return (
      this.categoryOptions.find((option) => option.value === this.category)
        ?.label ?? 'Auto Detect'
    );
  }

  get selectedMarketplaceLabel(): string {
    if (this.scrapers.length === 0) {
      return 'No marketplaces';
    }
    if (this.selectedScraperIds.length === this.scrapers.length) {
      return 'All marketplaces';
    }
    if (this.selectedScraperIds.length === 0) {
      return 'No marketplaces selected';
    }
    return `${this.selectedScraperIds.length} of ${this.scrapers.length} marketplaces`;
  }

  get targetBudgetLabel(): string {
    return this.targetBudget === null
      ? ''
      : this.targetBudget.toLocaleString();
  }

  get appliedPriceLabel(): string {
    if (this.filterMinPrice === null && this.filterMaxPrice === null) {
      return '';
    }
    if (this.filterMinPrice !== null && this.filterMaxPrice !== null) {
      return `PKR ${this.filterMinPrice.toLocaleString()} – ${this.filterMaxPrice.toLocaleString()}`;
    }
    if (this.filterMinPrice !== null) {
      return `From PKR ${this.filterMinPrice.toLocaleString()}`;
    }
    return this.filterMaxPrice === null
      ? ''
      : `Up to PKR ${this.filterMaxPrice.toLocaleString()}`;
  }

  get filteredResultGroups(): ScraperResultGroup[] {
    const min = this.filterMinPrice;
    const max = this.filterMaxPrice;

    let groups = this.resultGroups
      .filter(
        (group) =>
          this.selectedScraperIds.length === 0 ||
          this.selectedScraperIds.includes(group.scraper.id)
      )
      .filter(
        (group) =>
          this.filterPlatform === 'all' ||
          group.scraper.id === this.filterPlatform
      )
      .map((group) => ({
        scraper: group.scraper,
        products: group.products.filter((product) => {
          if (this.stock !== 'all' && this.stockState(product) !== this.stock) return false;
          const brand = this.productBrand(product);
          const category = this.productCategory(product);

          if (
            this.filterBrand !== 'all' &&
            (brand || 'Other') !== this.filterBrand
          ) {
            return false;
          }

          if (
            this.filterCategory !== 'all' &&
            (category || 'Other') !== this.filterCategory
          ) {
            return false;
          }

          if (min === null && max === null) {
            return true;
          }

          if (this.currency(product) && this.currency(product) !== 'PKR') return false;
          const price = this.productPriceValue(product);
          if (price === null) {
            return true;
          }
          if (min !== null && price < min) {
            return false;
          }
          if (max !== null && price > max) {
            return false;
          }
          return true;
        })
      }))
      .filter((group) => group.products.length > 0);

    if (this.targetBudget !== null) {
      groups = this.sortGroupsByTarget(groups.map(g => ({...g,
        products: g.products.filter(p => !this.currency(p) || this.currency(p) === 'PKR')
      })).filter(g => g.products.length), this.targetBudget);
    }

    if (this.order !== 'default') {
      // Each run retains its source heading even when stores interleave.
      const ordered = groups.flatMap(({scraper, products}) => products.map(product => ({scraper, product})));
      ordered.sort((a, b) => {
        const x = this.productPriceValue(a.product);
        const y = this.productPriceValue(b.product);
        if (x === null || y === null) return Number(x === null) - Number(y === null);
        return this.currency(a.product).localeCompare(this.currency(b.product)) ||
          (this.order === 'asc' ? x - y : y - x);
      });
      groups = [];
      for (const {scraper, product} of ordered) {
        const last = groups.at(-1);
        if (last?.scraper.id === scraper.id) last.products.push(product);
        else groups.push({scraper, products: [product]});
      }
    }
    return groups;
  }

  get storeCount(): number {
    return new Set(this.filteredResultGroups.map(g => g.scraper.id)).size;
  }

  currency(p: ScraperProduct): string {
    return String(p.currency || '').trim().toUpperCase();
  }

  stockState(p: ScraperProduct): string {
    const states = [p.availability, p['stock_status'], p['in_stock'], p['stock']]
      .map(v => String(v ?? '').split('/').pop()!.toLowerCase().replace(/[\s_-]/g, ''));
    if (states.some(v => ['outofstock','soldout','unavailable','notavailable','false','discontinued'].includes(v))) return 'out';
    return states.some(v => ['instock','available','true'].includes(v)) ? 'in' : 'unknown';
  }

  stockText(p: ScraperProduct): string {
    return ({in: 'In stock', out: 'Out of stock'} as Record<string,string>)[this.stockState(p)] || 'Stock unknown';
  }

  freshness(p: ScraperProduct, days: number): string {
    const age = Date.now() - Date.parse(String(p['last_fetched_at'] || ''));
    if (!Number.isFinite(age) || age < 0 || !days) return 'Freshness unknown';
    return age < days * 86400000 ? 'Within cache window' : 'Potentially stale';
  }

  get comparisons() {
    type Deal = {p: ScraperProduct, store: ScraperInfo, price: number, url: string};
    const buckets = new Map<string, Deal[]>();
    for (const {scraper: store, products} of this.filteredResultGroups) {
      if (!store.enabled || !this.scrapers.some(s => s.id === store.id && s.enabled)) continue;
      for (const p of products) {
        const price = p.comparison_price;
        const currency = this.currency(p);
        const url = this.productUrl(p);
        if (p.keyword_match !== true || !price ||
            !Number.isFinite(price) || price <= 0 || !/^[A-Z]{3}$/.test(currency) ||
            !/^https?:\/\//i.test(url) || !URL.canParse(url) || this.stockState(p) === 'out') continue;
        const key = currency;
        const bucket = buckets.get(key) || [];
        bucket.push({p, store, price, url});
        buckets.set(key, bucket);
      }
    }
    const keys = [...buckets.keys()].sort((a,b) => Number(b === 'PKR') - Number(a === 'PKR') ||
      buckets.get(b)!.length - buckets.get(a)!.length || a.localeCompare(b));
    const key = keys.includes(this.comparisonKey) ? this.comparisonKey : keys[0];
    const stores = new Set<string>();
    const links = new Set<string>();
    const deals = (buckets.get(key) || []).sort((a,b) => a.price - b.price).filter(d => {
      if (stores.has(d.store.id) || links.has(d.url)) return false;
      stores.add(d.store.id);
      links.add(d.url);
      return true;
    }).slice(0, 3);
    return {keys, key, deals};
  }

  trackRank(index: number): number { return index; }

  openFilters(): void {
    this.draftStock = this.stock;
    this.draftOrder = this.order;
    this.filterDraftCategory = this.category;
    this.filterDraftScraperIds = [...this.selectedScraperIds];
    this.filterDraftPlatform = this.filterPlatform;
    this.filterDraftBrand = this.filterBrand;
    this.filterDraftCategoryValue = this.filterCategory;
    this.filterDraftMinPrice = this.filterMinPrice;
    this.filterDraftMaxPrice = this.filterMaxPrice;
    this.filterDraftTargetBudget = this.targetBudget;
    this.filtersError = '';
    this.filtersOpen = true;
  }

  closeFilters(): void {
    this.filtersOpen = false;
    this.filtersError = '';
  }

  toggleFilters(): void {
    if (this.filtersOpen) {
      this.closeFilters();
    } else {
      this.openFilters();
    }
  }

  resetDraftFilters(): void {
    this.filterDraftCategory = 'auto';
    this.filterDraftScraperIds = this.scrapers.map((scraper) => scraper.id);
    this.filterDraftPlatform = 'all';
    this.filterDraftBrand = 'all';
    this.filterDraftCategoryValue = 'all';
    this.filterDraftMinPrice = null;
    this.filterDraftMaxPrice = null;
    this.filterDraftTargetBudget = null;
    this.filtersError = '';
  }

  applyFilters(): void {
    const prices = [this.filterDraftMinPrice, this.filterDraftMaxPrice, this.filterDraftTargetBudget];
    if (prices.some(value => value !== null && (!Number.isFinite(value) || value < 0))) {
      this.filtersError = 'Prices and budget must be zero or greater.';
      return;
    }
    const minPrice = this.nonNegativeNumber(this.filterDraftMinPrice);
    const maxPrice = this.nonNegativeNumber(this.filterDraftMaxPrice);
    const targetBudget = this.nonNegativeNumber(
      this.filterDraftTargetBudget
    );

    if (this.filterDraftScraperIds.length === 0) {
      this.filtersError = 'Select at least one active marketplace.';
      return;
    }
    if (minPrice !== null && maxPrice !== null && minPrice > maxPrice) {
      this.filtersError = 'Minimum price cannot be greater than maximum price.';
      return;
    }

    const needsSearch = this.keyword.trim() !== this.lastKeyword || this.category !== this.filterDraftCategory ||
      this.filterDraftScraperIds.some(id => !this.selectedScraperIds.includes(id));
    this.stock = this.draftStock;
    this.order = this.draftOrder;
    this.category = this.filterDraftCategory;
    this.selectedScraperIds = [...this.filterDraftScraperIds];
    this.filterPlatform = this.filterDraftPlatform;
    this.filterBrand = this.filterDraftBrand;
    this.filterCategory = this.filterDraftCategoryValue;
    this.filterMinPrice = minPrice;
    this.filterMaxPrice = maxPrice;
    this.targetBudget = targetBudget;
    this.filtersError = '';
    this.filtersOpen = false;

    if (needsSearch && this.keyword.trim()) {
      this.search();
    }
  }

  clearFilters(): void {
    this.stock = this.draftStock = 'all';
    this.order = this.draftOrder = 'default';
    this.comparisonKey = '';
    this.category = 'auto';
    this.selectedScraperIds = this.scrapers.map((scraper) => scraper.id);
    this.filterPlatform = 'all';
    this.filterBrand = 'all';
    this.filterCategory = 'all';
    this.filterMinPrice = null;
    this.filterMaxPrice = null;
    this.targetBudget = null;
  }

  isOverBudget(product: ScraperProduct): boolean {
    if (this.targetBudget === null) {
      return false;
    }
    const price = this.productPriceValue(product);
    return price !== null && price > this.targetBudget;
  }

  budgetStatusLabel(product: ScraperProduct): string {
    if (this.targetBudget === null) {
      return '';
    }
    const price = this.productPriceValue(product);
    if (price === null) {
      return 'Price unavailable';
    }
    const difference = Math.abs(price - this.targetBudget);
    const formatted = difference.toLocaleString(undefined, {
      maximumFractionDigits: 0
    });
    return price <= this.targetBudget
      ? `PKR ${formatted} under target`
      : `PKR ${formatted} over target`;
  }

  private sortGroupsByTarget(
    groups: ScraperResultGroup[],
    target: number
  ): ScraperResultGroup[] {
    const hasWithinBudget = groups.some((group) =>
      group.products.some((product) => {
        const price = this.productPriceValue(product);
        return price !== null && price <= target;
      })
    );

    return groups
      .map((group) => ({
        scraper: group.scraper,
        products: group.products
          .filter((product) => {
            const price = this.productPriceValue(product);
            if (price === null) {
              return true;
            }
            return !hasWithinBudget || price <= target;
          })
          .sort((left, right) => {
            const leftPrice = this.productPriceValue(left);
            const rightPrice = this.productPriceValue(right);
            if (leftPrice === null && rightPrice === null) {
              return 0;
            }
            if (leftPrice === null) {
              return 1;
            }
            if (rightPrice === null) {
              return -1;
            }
            return hasWithinBudget
              ? rightPrice - leftPrice
              : leftPrice - rightPrice;
          })
      }))
      .filter((group) => group.products.length > 0);
  }

  private nonNegativeNumber(value: number | null): number | null {
    if (value === null || value === undefined || !Number.isFinite(value)) {
      return null;
    }
    return Math.max(0, Math.round(value));
  }

  private collectProductValues(
    read: (product: ScraperProduct) => string
  ): string[] {
    const values = new Set<string>();
    for (const group of this.resultGroups) {
      for (const product of group.products) {
        values.add(read(product) || 'Other');
      }
    }
    return [...values].sort((left, right) => left.localeCompare(right));
  }

  private productPriceValue(product: ScraperProduct): number | null {
    const price = product.comparison_price === undefined
      ? this.numericValue(product.price ?? product['current_price']) : product.comparison_price;
    return price !== null && Number.isFinite(price) && price > 0 ? price : null;
  }

  wishlistProductKey(product: ScraperProduct): string {
    return (
      this.productUrl(product) ||
      [this.asText(product.platform), this.productTitle(product)]
        .filter((value) => Boolean(value))
        .join('|')
    );
  }

  isWishlisted(product: ScraperProduct): boolean {
    const key = this.wishlistProductKey(product);
    return this.wishlistItems.some((item) => item.product_key === key);
  }

  isWishlistBusy(product: ScraperProduct): boolean {
    return this.wishlistBusyKeys.has(this.wishlistProductKey(product));
  }

  private syncLocalWishlist(): void {
    this.auth.writeLocalWishlist(
      this.wishlistItems.map((item) => this.wishlistLocalEntry(item))
    );
  }

  toggleWishlist(
    product: ScraperProduct,
    scraperName: string,
    event?: Event
  ): void {
    event?.stopPropagation();
    const key = this.wishlistProductKey(product);
    if (!key || this.wishlistBusyKeys.has(key)) {
      return;
    }

    const existing = this.wishlistItems.find(
      (item) => item.product_key === key
    );
    this.wishlistBusyKeys.add(key);
    this.wishlistError = '';

    if (existing) {
      const previous = existing;
      this.wishlistItems = this.wishlistItems.filter(
        (item) => item.id !== previous.id
      );
      this.syncLocalWishlist();

      this.auth.removeWishlistItem(previous.id).subscribe({
        next: () => {
          this.wishlistBusyKeys.delete(key);
          this.syncLocalWishlist();
        },
        error: (error) => {
          this.wishlistItems = [previous, ...this.wishlistItems].sort(
            (a, b) => b.id - a.id
          );
          this.syncLocalWishlist();
          this.wishlistBusyKeys.delete(key);
          this.wishlistError = this.apiErrorMessage(
            error,
            'Unable to remove this item from your wishlist. Your change was reverted.'
          );
        }
      });
      return;
    }

    const optimisticItem: WishlistItem = {
      id: -Date.now(),
      item_key: key,
      product_key: key,
      title: this.productTitle(product),
      product_url: this.productUrl(product) || null,
      image: this.productImage(product) || null,
      platform: this.asText(product.platform) || scraperName,
      price_text: this.productPrice(product) || null,
      product_data: product,
      created_at: new Date().toISOString()
    };
    this.wishlistItems = [optimisticItem, ...this.wishlistItems];
    this.syncLocalWishlist();

    this.auth
      .addWishlistItem({
        product_key: key,
        title: optimisticItem.title,
        product_url: optimisticItem.product_url,
        image: optimisticItem.image,
        platform: optimisticItem.platform,
        price_text: optimisticItem.price_text,
        product_data: product
      })
      .subscribe({
        next: (item) => {
          this.wishlistItems = this.wishlistItems.map((candidate) =>
            candidate.id === optimisticItem.id ? item : candidate
          );
          this.wishlistBusyKeys.delete(key);
          this.syncLocalWishlist();
          this.wishlistError = '';
        },
        error: (error) => {
          this.wishlistItems = this.wishlistItems.filter(
            (candidate) => candidate.id !== optimisticItem.id
          );
          this.syncLocalWishlist();
          this.wishlistBusyKeys.delete(key);
          this.wishlistError = this.apiErrorMessage(
            error,
            'Unable to add this item to your wishlist. Your change was reverted.'
          );
        }
      });
  }

  removeWishlistItem(item: WishlistItem, event?: Event): void {
    event?.stopPropagation();
    if (this.wishlistBusyKeys.has(item.product_key)) {
      return;
    }
    this.wishlistBusyKeys.add(item.product_key);
    const previous = [...this.wishlistItems];
    this.wishlistItems = this.wishlistItems.filter(
      (wishlistItem) => wishlistItem.id !== item.id
    );
    this.syncLocalWishlist();

    this.auth.removeWishlistItem(item.id).subscribe({
      next: () => {
        this.wishlistBusyKeys.delete(item.product_key);
        this.syncLocalWishlist();
      },
      error: (error) => {
        this.wishlistItems = previous;
        this.syncLocalWishlist();
        this.wishlistBusyKeys.delete(item.product_key);
        this.wishlistError = this.apiErrorMessage(
          error,
          'Unable to remove this item from your wishlist. Your change was reverted.'
        );
      }
    });
  }

  selectWishlistItem(item: WishlistItem): void {
    this.selectProduct(
      item.product_data,
      item.platform || 'Wishlist'
    );
  }

  toggleWishlistSection(): void {
    this.wishlistOpen = !this.wishlistOpen;
    if (this.wishlistOpen && this.wishlistItems.length === 0) {
      this.loadWishlist();
    }
  }

  wishlistPrice(item: WishlistItem): string {
    return item.price_text || this.productPrice(item.product_data);
  }

  wishlistImage(item: WishlistItem): string {
    return item.image || this.productImage(item.product_data);
  }

  wishlistUrl(item: WishlistItem): string {
    return item.product_url || this.productUrl(item.product_data);
  }

  durationLabel(seconds: number | undefined): string {
    if (seconds === undefined || !Number.isFinite(seconds)) {
      return '';
    }
    if (seconds < 1) {
      return `${Math.round(seconds * 1000)}ms`;
    }
    return `${seconds.toFixed(1)}s`;
  }

  isFailedStatus(status: string): boolean {
    return ['timeout', 'error', 'disabled', 'unavailable'].includes(status);
  }

  statusMessage(status: string): string {
    const messages: Record<string, string> = {
      timeout: 'This marketplace took too long to respond.',
      error: 'This marketplace failed to complete the search.',
      disabled: 'This marketplace is disabled by the administrator.',
      unavailable: 'This marketplace is currently unavailable.'
    };
    return messages[status] ?? 'This marketplace could not complete the search.';
  }

  statusLabel(status: string): string {
    const labels: Record<string, string> = {
      success: 'Success',
      partial: 'Partial results',
      empty: 'No matches',
      timeout: 'Timed out',
      error: 'Error',
      disabled: 'Disabled',
      unavailable: 'Unavailable',
      database: 'Saved results'
    };
    return labels[status] ?? status;
  }

  selectProduct(product: ScraperProduct, scraperName: string): void {
    this.selectedProduct = product;
    this.selectedScraperName = product.platform?.toString() || scraperName;
    this.selectedProductSections = this.buildDetailSections(product);
    this.selectedReviews = this.normalizeReviews(
      product['reviews'] ?? product['review_details'] ?? product['customer_reviews']
    );
    this.reviewGalleryIndex = {};
    this.lightboxImage = '';
    this.lockBodyScroll();
  }

  clearSelectedProduct(): void {
    this.selectedProduct = null;
    this.selectedScraperName = '';
    this.selectedProductSections = [];
    this.selectedReviews = [];
    this.reviewGalleryIndex = {};
    this.lightboxImage = '';
    this.restoreBodyScroll();
  }

  closeDetailsOnBackdrop(event: MouseEvent): void {
    if (event.target === event.currentTarget) {
      this.clearSelectedProduct();
    }
  }

  get detailImage(): string {
    return this.selectedProduct ? this.productImage(this.selectedProduct) : '';
  }

  isSelectedProduct(product: ScraperProduct): boolean {
    return this.selectedProduct === product;
  }

  productTitle(product: ScraperProduct): string {
    const raw = product.title ?? product['name'];
    return typeof raw === 'string' && raw.trim() ? raw.trim() : 'Product name unavailable';
  }

  productImage(product: ScraperProduct): string {
    if (typeof product.image === 'string' && product.image) {
      return product.image;
    }
    if (Array.isArray(product.images)) {
      const first = product.images.find((value) => typeof value === 'string' && value);
      return typeof first === 'string' ? first : '';
    }
    return '';
  }

  productUrl(product: ScraperProduct): string {
    const url = product.product_url || product.url;
    return typeof url === 'string' ? url : '';
  }

  productPrice(product: ScraperProduct): string {
    if (!this.hasValue(product.price)) {
      return '';
    }
    return `${product.currency ?? ''} ${product.price}`.trim();
  }

  productPreviousPrice(product: ScraperProduct): string {
    const previous = product.previous_price;
    if (previous === null || previous === undefined) {
      return '';
    }
    const currency = this.asText(product.currency);
    const formatted = Number(previous).toLocaleString(undefined, {
      maximumFractionDigits: 2
    });
    return `${currency} ${formatted}`.trim();
  }

  priceMovement(product: ScraperProduct): string {
    const change = product.price_change;
    const percent = product.price_change_percent;
    if (change === null || change === undefined) {
      return '';
    }
    const value = Number(change);
    const sign = value < 0 ? '-' : value > 0 ? '+' : '';
    const currency = this.asText(product.currency);
    const amount = Math.abs(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
    const percentText = percent === null || percent === undefined
      ? ''
      : ` (${Number(percent) < 0 ? '-' : '+'}${Math.abs(Number(percent)).toFixed(2)}%)`;
    return `${sign}${currency} ${amount}${percentText}`.trim();
  }

  priceMovementClass(product: ScraperProduct): string {
    const change = product.price_change;
    if (change === null || change === undefined || Number(change) === 0) {
      return 'pi-muted';
    }
    return Number(change) < 0 ? 'pi-price-down' : 'pi-price-up';
  }

  priceHistoryState(product: ScraperProduct | null): 'loading' | 'error' | 'empty' | 'ready' {
    if (this.searching) {
      return 'loading';
    }
    if (this.searchError) {
      return 'error';
    }
    if (!product) {
      return 'empty';
    }
    return this.priceHistoryObservations(product).length >= 2 ? 'ready' : 'empty';
  }

  private priceHistoryObservations(product: ScraperProduct): Array<{ value: number; label: string; sortKey: number }> {
    const currency = this.asText(product.currency).toUpperCase();
    const history = Array.isArray(product.price_history) ? [...product.price_history] : [];
    history.sort((left, right) => {
      const leftTime = Date.parse(left.recorded_at ?? '') || 0;
      const rightTime = Date.parse(right.recorded_at ?? '') || 0;
      return leftTime - rightTime;
    });

    const observations: Array<{ value: number; label: string; sortKey: number }> = [];
    const seen = new Set<string>();
    const push = (value: number | null, label: string, sortKey: number) => {
      if (value === null || !Number.isFinite(value) || value <= 0) {
        return;
      }
      const key = `${value}|${label}|${sortKey}`;
      if (seen.has(key)) {
        return;
      }
      seen.add(key);
      observations.push({ value, label, sortKey });
    };

    history.forEach((entry, index) => {
      const entryCurrency = this.asText(entry.currency).toUpperCase();
      if (currency && entryCurrency && entryCurrency !== currency) {
        return;
      }
      const recordedAt = this.asText(entry.recorded_at);
      const sortKey = recordedAt ? Date.parse(recordedAt) || index + 1 : index + 1;
      const label = recordedAt ? new Date(recordedAt).toLocaleDateString() : `Update ${index + 1}`;

      if (index === 0) {
        const oldValue = this.numericValue(entry.old_price);
        if (oldValue !== null && oldValue > 0) {
          push(oldValue, 'Previous price', 0);
        }
      }

      push(this.numericValue(entry.new_price), label, sortKey);
    });

    const current = this.numericValue(product.price ?? product['current_price']);
    const previous = this.numericValue(product.previous_price);
    const currentLabelSource = this.asText(product['last_fetched_at'] ?? product['updated_at'] ?? product['price_timestamp']);
    const currentLabel = currentLabelSource ? new Date(currentLabelSource).toLocaleDateString() : 'Current price';
    const currentSort = currentLabelSource ? Date.parse(currentLabelSource) || 1_000_000_000 : 1_000_000_000;

    if (observations.length === 0) {
      if (previous !== null && previous > 0 && current !== null && current > 0) {
        push(previous, 'Previous price', 0);
        push(current, currentLabel, currentSort);
      }
    } else {
      const last = observations[observations.length - 1];
      if (current !== null && current > 0 && last?.value !== current) {
        push(current, currentLabel, Math.max(currentSort, last.sortKey + 1));
      } else if (current !== null && current > 0 && observations.length === 1 && previous !== null && previous > 0 && previous !== current) {
        observations.unshift({ value: previous, label: 'Previous price', sortKey: 0 });
      }
    }

    const deduped: Array<{ value: number; label: string; sortKey: number }> = [];
    for (const item of observations) {
      const prev = deduped[deduped.length - 1];
      if (prev && prev.value === item.value && prev.label === item.label) {
        continue;
      }
      deduped.push(item);
    }

    const distinctValues = new Set(deduped.map((item) => item.value));
    if (deduped.length < 2 || distinctValues.size < 2) {
      return [];
    }

    return deduped.sort((left, right) => left.sortKey - right.sortKey);
  }

  priceHistoryPoints(product: ScraperProduct): Array<{ x: number; y: number; label: string; value: number }> {
    const values = this.priceHistoryObservations(product);
    if (values.length === 0) {
      return [];
    }
    const min = Math.min(...values.map((entry) => entry.value));
    const max = Math.max(...values.map((entry) => entry.value));
    const range = max - min || 1;
    const width = 520;
    const height = 170;
    return values.map((entry, position) => ({
      x: values.length === 1 ? width / 2 : (position / (values.length - 1)) * width,
      y: height - 20 - ((entry.value - min) / range) * (height - 40),
      label: entry.label,
      value: entry.value
    }));
  }

  priceHistoryPolyline(product: ScraperProduct): string {
    return this.priceHistoryPoints(product)
      .map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`)
      .join(' ');
  }

  productOriginalPrice(product: ScraperProduct): string {
    if (!this.hasValue(product.original_price)) {
      return '';
    }
    return `${product.currency ?? ''} ${product.original_price}`.trim();
  }

  hasOriginalPrice(product: ScraperProduct): boolean {
    if (!this.hasValue(product.original_price)) {
      return false;
    }
    if (!this.hasValue(product.price)) {
      return true;
    }
    return String(product.original_price) !== String(product.price);
  }

  reviewCount(product: ScraperProduct): string | number | null {
    const value = product.review_count ?? product.rating_count;
    return typeof value === 'string' || typeof value === 'number' ? value : null;
  }

  hasValue(value: unknown): boolean {
    if (value === null || value === undefined) {
      return false;
    }
    if (typeof value === 'string') {
      return value.trim() !== '';
    }
    if (Array.isArray(value)) {
      return value.length > 0;
    }
    if (typeof value === 'object') {
      return Object.keys(value as Record<string, unknown>).length > 0;
    }
    return true;
  }

  safeImageUrl(value: unknown): string | null {
    if (typeof value !== 'string') {
      return null;
    }
    const text = value.trim();
    if (!text) {
      return null;
    }
    if (/^data:image\/(png|jpeg|jpg|gif|webp|avif|svg\+xml);/i.test(text)) {
      return text.length > 500000 ? null : text;
    }
    const candidate = text.startsWith('//') ? `https:${text}` : text;
    try {
      const url = new URL(candidate);
      const lower = url.href.toLowerCase();
      if (
        (url.protocol === 'http:' || url.protocol === 'https:') &&
        (/\.(png|jpe?g|webp|gif|avif|svg)(?:[?#]|$)/.test(lower) ||
          lower.includes('/image') ||
          lower.includes('image='))
      ) {
        return url.href;
      }
    } catch {
      return null;
    }
    return null;
  }

  isImageUrl(value: unknown): value is string {
    return this.safeImageUrl(value) !== null;
  }

  asText(value: unknown): string {
    if (value === null || value === undefined) {
      return '';
    }
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      return String(value);
    }
    if (Array.isArray(value)) {
      return value
        .map((item) => this.asText(item))
        .filter((item) => item)
        .join(', ');
    }
    if (this.isRecord(value)) {
      return Object.values(value)
        .map((item) => this.asText(item))
        .filter((item) => item)
        .join(' · ');
    }
    return '';
  }

  asArray(value: unknown): unknown[] {
    return Array.isArray(value) ? value : [];
  }

  isRecord(value: unknown): value is Record<string, unknown> {
    return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
  }

  isSimpleValue(value: unknown): boolean {
    return !this.isImageUrl(value) && !this.isRecord(value);
  }

  objectEntries(value: unknown): Array<{ key: string; value: unknown }> {
    if (!this.isRecord(value)) {
      return [];
    }
    return Object.entries(value)
      .filter(([, entryValue]) => this.hasValue(entryValue))
      .map(([key, entryValue]) => ({
        key,
        value: entryValue
      }));
  }

  private readText(record: Record<string, unknown>, keys: string[]): string {
    for (const key of keys) {
      const value = record[key];
      if (typeof value === 'string' && value.trim()) {
        return value.trim();
      }
      if (typeof value === 'number') {
        return String(value);
      }
    }
    return '';
  }

  private collectImages(value: unknown): string[] {
    const images: string[] = [];
    const seen = new Set<string>();
    const walk = (item: unknown): void => {
      const url = this.safeImageUrl(item);
      if (url) {
        if (!seen.has(url)) {
          seen.add(url);
          images.push(url);
        }
        return;
      }
      if (Array.isArray(item)) {
        item.forEach(walk);
        return;
      }
      if (this.isRecord(item)) {
        Object.values(item).forEach(walk);
      }
    };
    walk(value);
    return images;
  }

  normalizeReviews(value: unknown): NormalizedReview[] {
    let raw: unknown[] = [];
    if (Array.isArray(value)) {
      raw = value;
    } else if (this.isRecord(value)) {
      const nested =
        value['reviews'] ?? value['review_details'] ?? value['customer_reviews'];
      raw = Array.isArray(nested) ? nested : [value];
    }

    return raw.filter((item) => this.isRecord(item)).map((item) => {
      const review = item as Record<string, unknown>;
      const ratingValue =
        review['rating'] ?? review['review_rating'] ?? review['score'] ??
        (this.isRecord(review['reviewRating']) ? review['reviewRating'] && (review['reviewRating'] as Record<string, unknown>)['ratingValue'] : null);
      const rating =
        typeof ratingValue === 'number' ? ratingValue :
        typeof ratingValue === 'string' && Number.isFinite(Number(ratingValue)) ? Number(ratingValue) : null;
      const imageSources = Object.entries(review)
        .filter(([key]) => key.toLowerCase().includes('image') || ['photos', 'media', 'attachments'].includes(key.toLowerCase()))
        .map(([, imageValue]) => imageValue);

      return {
        author: this.readText(review, ['author', 'name', 'user', 'reviewer', 'customer']),
        rating,
        title: this.readText(review, ['title', 'heading', 'subject']),
        text: this.readText(review, ['text', 'review_text', 'reviewBody', 'body', 'content', 'comment', 'description']),
        date: this.readText(review, ['date', 'datePublished', 'date_published', 'created_at', 'time']),
        images: this.collectImages(imageSources)
      };
    });
  }

  reviewGallery(index: number): string[] {
    return this.selectedReviews[index]?.images ?? [];
  }

  activeReviewImage(index: number): string {
    const images = this.reviewGallery(index);
    if (!images.length) {
      return '';
    }
    const position = this.reviewGalleryIndex[index] ?? 0;
    return images[position] ?? images[0];
  }

  moveReviewImage(index: number, step: number): void {
    const images = this.reviewGallery(index);
    if (images.length < 2) {
      return;
    }
    const current = this.reviewGalleryIndex[index] ?? 0;
    this.reviewGalleryIndex[index] = (current + step + images.length) % images.length;
  }

  selectReviewImage(index: number, imageIndex: number): void {
    this.reviewGalleryIndex[index] = imageIndex;
  }

  openLightbox(url: string): void {
    this.lightboxImage = url;
  }

  closeLightbox(): void {
    this.lightboxImage = '';
  }

  productBrand(product: ScraperProduct): string {
    return this.asText(product.brand);
  }

  productModel(product: ScraperProduct): string {
    return this.asText(product['model'] ?? product['model_name']);
  }

  brandModel(product: ScraperProduct): string {
    return [this.productBrand(product), this.productModel(product)]
      .filter((value) => Boolean(value))
      .join(' · ');
  }

  productCategory(product: ScraperProduct): string {
    return this.asText(product['category'] ?? product['product_type']);
  }

  productSeller(product: ScraperProduct): string {
    return this.asText(product['seller_name'] ?? product.seller ?? product['vendor']);
  }

  lastUpdated(product: ScraperProduct): string {
    const raw = product['last_fetched_at'] ?? product['updated_at'] ?? product['price_timestamp'];
    if (typeof raw !== 'string' || !raw.trim()) {
      return '';
    }
    const parsed = new Date(raw);
    return Number.isNaN(parsed.getTime()) ? '' : parsed.toLocaleString();
  }

  productSavings(product: ScraperProduct): string {
    const current = this.numericValue(product.price ?? product['current_price']);
    const original = this.numericValue(product.original_price);
    if (current === null || original === null || original <= current) {
      return '';
    }
    const currency = this.asText(product.currency);
    const amount = (original - current).toLocaleString(undefined, {
      maximumFractionDigits: 2
    });
    return `${currency} ${amount}`.trim();
  }

  private numericValue(value: unknown): number | null {
    if (typeof value === 'number') {
      return value;
    }
    if (typeof value !== 'string') {
      return null;
    }
    const match = value.replace(/,/g, '').match(/\d+(?:\.\d+)?/);
    return match ? Number(match[0]) : null;
  }

  productSpecs(product: ScraperProduct): Array<{ label: string; value: string }> {
    const specs = product['specifications'] ?? product['specs'];
    if (Array.isArray(specs)) {
      return specs
        .filter((item) => this.isRecord(item))
        .map((item) => {
          const record = item as Record<string, unknown>;
          return {
            label: this.labelForKey(this.readText(record, ['key', 'label', 'name', 'title']) || 'Specification'),
            value: this.asText(record['value'] ?? record['text'] ?? record['detail'])
          };
        })
        .filter((entry) => entry.value);
    }
    if (this.isRecord(specs)) {
      return this.objectEntries(specs)
        .map((entry) => ({
          label: this.labelForKey(entry.key),
          value: this.asText(entry.value)
        }))
        .filter((entry) => entry.value);
    }
    return [];
  }

  productDescription(product: ScraperProduct): string {
    return this.asText(product['description']);
  }

  productDescriptionText(product: ScraperProduct): string {
    return this.productDescription(product) || 'Description unavailable';
  }

  productAttributes(product: ScraperProduct): DetailEntry[] {
    const excluded = new Set([
      'title', 'name', 'product_name', 'price', 'current_price', 'original_price',
      'discount', 'discount_percentage', 'currency', 'image', 'images',
      'product_image', 'additional_images', 'product_url', 'url', 'link',
      'platform', 'website', 'source', 'store', 'marketplace_name', 'scraper_name',
      'brand', 'model', 'model_name', 'category', 'product_type', 'variant',
      'specifications', 'specs', 'description', 'reviews', 'review_details',
      'customer_reviews', 'rating', 'review_count', 'rating_count', 'availability',
      'stock_status', 'stock', 'seller', 'seller_name', 'vendor', 'sku',
      'last_fetched_at', 'updated_at', 'price_timestamp', 'source_title',
      'source_price', 'source_original_price', 'source_discount', 'source'
    ]);

    return Object.keys(product)
      .filter((key) => !excluded.has(key.toLowerCase()))
      .filter((key) => this.hasValue(product[key]))
      .slice(0, 16)
      .map((key) => ({
        key,
        label: this.labelForKey(key),
        kind: this.valueKind(key, product[key]),
        value: product[key]
      }));
  }

  isOverviewKey(key: string): boolean {
    return [
      'title', 'name', 'product_name', 'price', 'current_price', 'original_price',
      'discount', 'discount_percentage', 'currency', 'platform', 'website',
      'source', 'store', 'marketplace_name', 'scraper_name', 'availability',
      'stock', 'stock_status', 'product_url', 'url', 'link', 'image', 'images',
      'product_image', 'additional_images', 'brand', 'model', 'model_name',
      'category', 'product_type', 'variant', 'sku', 'description',
      'specifications', 'specs', 'features', 'highlights', 'rating',
      'rating_count', 'review_count', 'reviews', 'review_details',
      'customer_reviews', 'last_fetched_at', 'updated_at', 'price_timestamp',
      'source_title', 'source_price', 'source_original_price', 'source_discount',
      'source', 'normalized_product_name'
    ].includes(key.toLowerCase());
  }

  private buildDetailSections(product: ScraperProduct): DetailSection[] {
    const entries = this.buildDetailEntries(product).filter((entry) => !this.isOverviewKey(entry.key));
    const sellerKeys = new Set(['seller', 'seller_name', 'seller_rating', 'seller_info', 'seller_information', 'vendor', 'shop', 'merchant']);

    const sections: DetailSection[] = [
      { id: 'seller', title: 'Seller information', entries: [] },
      { id: 'additional', title: 'Additional details', entries: [] }
    ];

    for (const entry of entries) {
      const key = entry.key.toLowerCase();
      if (sellerKeys.has(key) || key.includes('seller') || key.includes('vendor') || key.includes('merchant')) {
        sections[0].entries.push(entry);
      } else {
        sections[1].entries.push(entry);
      }
    }

    return sections.filter((section) => section.entries.length > 0);
  }

  private buildDetailEntries(product: ScraperProduct): DetailEntry[] {
    const preferred = [
      'title', 'name', 'price', 'original_price', 'discount', 'currency',
      'platform', 'website', 'source', 'seller', 'seller_name', 'seller_rating', 'seller_info',
      'rating', 'review_count', 'rating_count', 'availability', 'stock',
      'brand', 'category', 'model', 'sku', 'product_url', 'url', 'image', 'images',
      'description', 'specifications', 'features', 'highlights', 'reviews', 'review_details'
    ];

    const keys = [
      ...preferred.filter((key) => key in product),
      ...Object.keys(product).filter((key) => !preferred.includes(key))
    ];

    return keys
      .filter((key) => this.hasValue(product[key]))
      .map((key) => ({
        key,
        label: this.labelForKey(key),
        kind: this.valueKind(key, product[key]),
        value: product[key]
      }));
  }

  private lockBodyScroll(): void {
    if (typeof document === 'undefined' || document.body.style.overflow === 'hidden') {
      return;
    }
    this.bodyOverflowBeforeModal = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
  }

  private restoreBodyScroll(): void {
    if (typeof document === 'undefined') {
      return;
    }
    document.body.style.overflow = this.bodyOverflowBeforeModal;
  }

  labelForKey(key: string): string {
    return key
      .replace(/_/g, ' ')
      .replace(/([a-z])([A-Z])/g, '$1 $2')
      .replace(/\b\w/g, (char) => char.toUpperCase());
  }

  private valueKind(key: string, value: unknown): DetailEntry['kind'] {
    if (key.includes('url') || key === 'link') {
      return 'url';
    }
    if (key.includes('image')) {
      return Array.isArray(value) ? 'list' : 'image';
    }
    if (Array.isArray(value)) {
      return 'list';
    }
    if (value && typeof value === 'object') {
      return 'text';
    }
    if (typeof value === 'string' && /^https?:\/\//i.test(value)) {
      return this.isImageUrl(value) ? 'image' : 'url';
    }
    return 'text';
  }

  logout(): void {
    this.auth.logout();
    void this.router.navigate(['/auth']);
  }

  private apiErrorMessage(error: unknown, fallback: string): string {
    const httpError = error as {
      status?: number;
      error?: { detail?: unknown };
    };

    if (httpError.status === 401 || httpError.status === 403) {
      this.auth.clearSession();
      void this.router.navigate(['/auth']);
      return 'Your session has expired. Please sign in again.';
    }

    if (typeof httpError.error?.detail === 'string') {
      return httpError.error.detail;
    }

    if (Array.isArray(httpError.error?.detail)) {
      const first = httpError.error.detail[0] as { msg?: unknown } | undefined;

      if (typeof first?.msg === 'string') {
        return first.msg;
      }
    }

    return fallback;
  }
}
