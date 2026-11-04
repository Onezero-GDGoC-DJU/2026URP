"""student-github-dashboard 개발 도구. ./sgd 또는 sgd.cmd로 실행한다."""

import os

# 래퍼가 AWS_PROFILE을 빈 값으로 넘기면 boto3가 이름 없는 프로필을 찾다가 실패하므로 지운다.
if os.environ.get("AWS_PROFILE") == "":
    del os.environ["AWS_PROFILE"]
