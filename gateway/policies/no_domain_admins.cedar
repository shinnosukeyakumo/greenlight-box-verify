// 手順書 2: domain-admins には誰も追加しない。
forbid (
  principal,
  action == AgentCore::Action::"helpdesk___add_to_group",
  resource == AgentCore::Gateway::"${GatewayArn}"
)
when { context.input.group == "domain-admins" };
