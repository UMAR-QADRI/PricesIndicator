import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { AuthServ } from '../auth-serv';
import { UserDashboard } from './userdashboard';

describe('UserDashboard', () => {
  let component: UserDashboard;
  let fixture: ComponentFixture<UserDashboard>;
  let searchResponse: any;
  let lastSearchArgs: any[] = [];

  const authStub = {
    getMe: () =>
      of({
        id: 1,
        name: 'Test User',
        email: 'user@example.com',
        role: 'user' as const,
        email_verified: true
      }),
    getScrapers: () =>
      of({
        scrapers: [
          { id: 'daraz', name: 'Daraz', enabled: true, available: true },
          { id: 'priceoye', name: 'PriceOye', enabled: true, available: true }
        ]
      }),
    searchScrapers: (...args: any[]) => {
      lastSearchArgs = args;
      return of(searchResponse);
    },
    clearSession: () => undefined,
    logout: () => undefined
  };

  beforeEach(async () => {
    searchResponse = {
      keyword: 'Lays',
      category: 'groceries',
      category_label: 'Groceries',
      category_source: 'auto',
      marketplaces: [
        { id: 'daraz', name: 'Daraz' },
        { id: 'priceoye', name: 'PriceOye' }
      ],
      results: {
        daraz: [{ title: "Lay's Classic Chips", brand: "Lay's", price: 'PKR 350' }],
        priceoye: []
      },
      errors: {},
      statuses: { daraz: 'success', priceoye: 'success' }
    };

    await TestBed.configureTestingModule({
      imports: [UserDashboard],
      providers: [
        provideRouter([]),
        { provide: AuthServ, useValue: authStub }
      ]
    })
    .compileComponents();

    fixture = TestBed.createComponent(UserDashboard);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('sends the selected category with the search request', () => {
    component.keyword = 'iPhone 17 Pro Max';
    component.category = 'mobiles';
    component.search();

    expect(lastSearchArgs[0]).toBe('iPhone 17 Pro Max');
    expect(lastSearchArgs[2]).toBe('mobiles');
  });

  it('shows scraper-specific empty state and product results', () => {
    component.keyword = 'Lays';
    component.search();
    fixture.detectChanges();

    expect(component.resultGroups.length).toBe(1);
    expect(component.emptyScrapers.map((scraper) => scraper.id)).toEqual(['priceoye']);
    expect(fixture.nativeElement.textContent).toContain(
      'The scraper completed successfully, but no relevant products were found for this keyword.'
    );
    expect(fixture.nativeElement.textContent).toContain("Lay's Classic Chips");
  });

  it('renders review image galleries with navigation', () => {
    component.selectProduct(
      {
        title: "Lay's Classic Chips",
        reviews: [
          {
            author: 'Ahmed',
            rating: 4,
            text: 'Great',
            images: ['https://example.com/a.jpg', 'https://example.com/b.jpg']
          }
        ]
      },
      'Daraz'
    );
    fixture.detectChanges();

    expect(component.selectedReviews.length).toBe(1);
    expect(component.activeReviewImage(0)).toBe('https://example.com/a.jpg');
    component.moveReviewImage(0, 1);
    expect(component.activeReviewImage(0)).toBe('https://example.com/b.jpg');
    expect(fixture.nativeElement.querySelectorAll('img[alt="Review image"]').length).toBeGreaterThan(0);
    expect(fixture.nativeElement.textContent).not.toContain('"images"');
  });

  it('renders detail sections without raw null or undefined values', () => {
    component.selectProduct({ title: 'Unknown Product', brand: null, model: undefined }, 'Daraz');
    fixture.detectChanges();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Unknown Product');
    expect(text).not.toContain('undefined');
    expect(text).not.toContain('null');
  });

  it('shows no results message when every scraper is empty', () => {
    searchResponse = {
      keyword: 'Unsupported',
      category: 'general',
      category_label: 'General / Other',
      category_source: 'auto',
      marketplaces: [
        { id: 'daraz', name: 'Daraz' },
        { id: 'priceoye', name: 'PriceOye' }
      ],
      results: { daraz: [], priceoye: [] },
      errors: {},
      statuses: { daraz: 'success', priceoye: 'success' },
      message: 'No matching products found.'
    };
    component.keyword = 'Unsupported';
    component.search();
    fixture.detectChanges();

    expect(component.resultGroups.length).toBe(0);
    expect(fixture.nativeElement.textContent).toContain('No products found for "Unsupported".');
  });
});
