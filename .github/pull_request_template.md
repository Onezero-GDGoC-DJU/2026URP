## 무엇을 왜

<!-- 변경 내용과 이유. 관련 명세 장(예: 명세 6-1) -->

## 확인

- [ ] 비밀값(`.pem`, secret, `.env`, `tfvars`, state)이 포함되지 않았다
- [ ] `docs/contracts/` 또는 명세 7장을 바꿨다면 3인 승인을 요청했다
- [ ] 테스트/로컬 실행으로 확인했다 (방법:  )

### 인프라 변경 시 (infra/)

- [ ] `terraform fmt`, `validate` 통과
- [ ] `terraform plan` 요약을 아래에 첨부
- [ ] plan에 NAT Gateway, ALB/NLB, Route 53, 추가 EC2/RDS가 없다

<details><summary>plan 요약</summary>

```
Plan: X to add, Y to change, Z to destroy.
```

</details>
