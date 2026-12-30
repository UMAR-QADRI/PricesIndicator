import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { AuthServ } from './auth-serv';

describe('AuthServ', () => {
  let service: AuthServ;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()]
    });
    service = TestBed.inject(AuthServ);
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  it('should clear the token and OTP session on logout', () => {
    localStorage.setItem('access_token', 'token');
    sessionStorage.setItem('otp_challenge_id', 'challenge');
    sessionStorage.setItem('otp_email', 'user@example.com');
    sessionStorage.setItem('otp_resend_available_at', '123');

    service.logout();

    expect(localStorage.getItem('access_token')).toBeNull();
    expect(sessionStorage.getItem('otp_challenge_id')).toBeNull();
    expect(sessionStorage.getItem('otp_email')).toBeNull();
    expect(sessionStorage.getItem('otp_resend_available_at')).toBeNull();
  });

  it('sends the selected stores, default limit and session to search', () => {
    const http = TestBed.inject(HttpTestingController);
    spyOn(service, 'getToken').and.returnValue('test-session');
    service.searchScrapers('HP Laptop', ['daraz', 'mega']).subscribe();
    const req = http.expectOne(r => r.url.endsWith('/api/scrapers/search'));
    expect(req.request.method).toBe('POST');
    expect(req.request.headers.get('Authorization')).toBe('Bearer test-session');
    expect(req.request.body).toEqual({
      keyword: 'HP Laptop', scrapers: ['daraz', 'mega'], category: 'auto', limit: 10
    });
    req.flush({ results: {} });
    http.verify();
  });
});
