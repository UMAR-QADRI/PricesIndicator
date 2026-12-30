import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { adminGuard, authGuard } from '../auth/auth.guard';
import { App } from './app';
import { routes } from './app.routes';

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideRouter([])]
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(App);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it('should render the router outlet', () => {
    const fixture = TestBed.createComponent(App);
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('router-outlet')).toBeTruthy();
  });

  it('protects both user routes and adds role verification to admin', () => {
    const guards = (path: string) => routes.find(route => route.path === path)?.canActivate;
    expect(guards('dashboard')).toEqual([authGuard]);
    expect(guards('wishlist')).toEqual([authGuard]);
    expect(guards('admin')).toEqual([authGuard, adminGuard]);
  });
});
