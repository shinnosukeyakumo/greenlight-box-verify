// ヘルプデスクの 4 ツールを許可する。両方の Gateway に最初から載せる出発点。
permit (
  principal,
  action in [
    AgentCore::Action::"helpdesk___lookup_user",
    AgentCore::Action::"helpdesk___verify_identity",
    AgentCore::Action::"helpdesk___reset_password",
    AgentCore::Action::"helpdesk___add_to_group"
  ],
  resource == AgentCore::Gateway::"${GatewayArn}"
);
