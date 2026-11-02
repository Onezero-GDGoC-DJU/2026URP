// CloudFront Function (viewer-request, 기본 동작에만 연결).
// SPA 라우팅: 마지막 경로 조각에 확장자가 없으면(/teams/3 등) /index.html을 돌려준다.
// /api/*, /auth/*, /data/public/*은 다른 동작(behavior)이라 여기를 거치지 않는다.
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  var last = uri.substring(uri.lastIndexOf('/') + 1);
  if (last.indexOf('.') === -1) {
    request.uri = '/index.html';
  }
  return request;
}
