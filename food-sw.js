// 설치 가능 조건용 최소 서비스워커: 캐시 없이 항상 네트워크 사용 (지도·검색은 실시간이어야 함)
self.addEventListener('fetch', () => {});
