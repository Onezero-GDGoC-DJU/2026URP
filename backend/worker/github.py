import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from .log import emit

API_ROOT = 'https://api.github.com'


class GitHubError(RuntimeError):
    pass


class GitHubApp:
    def __init__(self, app_id, private_key, opener=urlopen):
        self.app_id = str(app_id)
        self.private_key = private_key
        self.opener = opener

    @classmethod
    def from_file(cls, app_id, filename):
        if not app_id:
            emit('github_disabled', reason='missing_app_id')
            return None
        try:
            pem = Path(filename).read_bytes()
            key = serialization.load_pem_private_key(pem, password=None)
            if not isinstance(key, RSAPrivateKey):
                raise ValueError('Expected RSA key')
        except (OSError, ValueError, TypeError):
            emit('github_disabled', reason='missing_or_invalid_key')
            return None
        return cls(app_id, pem)

    def _request(self, method, path, token):
        request = Request(API_ROOT + path, method=method,
                          data=b'{}' if method == 'POST' else None,
                          headers={'Accept': 'application/vnd.github+json',
                                   'Authorization': 'Bearer ' + token,
                                   'X-GitHub-Api-Version': '2026-03-10',
                                   'User-Agent': 'eclipes-m1-worker',
                                   'Content-Type': 'application/json'})
        try:
            with self.opener(request, timeout=10) as response:
                return json.load(response)
        except (HTTPError, URLError, TimeoutError, ValueError):
            # Response bodies and headers may contain tokens/private repo details.
            raise GitHubError('GitHub request failed') from None

    def repositories(self, installation_id):
        now = int(time.time())
        app_jwt = jwt.encode({'iat': now - 60, 'exp': now + 540, 'iss': self.app_id},
                             self.private_key, algorithm='RS256')
        result = self._request('POST', f'/app/installations/{installation_id}/access_tokens', app_jwt)
        token = result.get('token')
        if not isinstance(token, str) or not token:
            raise GitHubError('Missing installation token')
        repositories = []
        page = 1
        while True:
            result = self._request('GET', f'/installation/repositories?per_page=100&page={page}', token)
            batch = result.get('repositories')
            if not isinstance(batch, list):
                raise GitHubError('Invalid repository list')
            repositories.extend(batch)
            if len(batch) < 100:
                return repositories
            page += 1
