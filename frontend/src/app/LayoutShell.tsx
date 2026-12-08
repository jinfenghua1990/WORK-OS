import {
  AccountBookOutlined,
  AppstoreOutlined,
  AuditOutlined,
  BankOutlined,
  CoffeeOutlined,
  DashboardOutlined,
  ProjectOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Layout, Menu, Space, Tag, Typography } from "antd";
import type { MenuProps } from "antd";
import { Outlet, useLocation, useNavigate } from "react-router-dom";

import { systemApi } from "@/shared/api/client";

const { Header, Sider, Content } = Layout;

const NAV_ITEMS: MenuProps["items"] = [
  { key: "/", icon: <DashboardOutlined />, label: "系统状态与路线" },
  { key: "/foundation", icon: <SafetyCertificateOutlined />, label: "L1 系统基础与原件" },
  { key: "/ledger", icon: <AccountBookOutlined />, label: "L2 财务基础引擎" },
  { key: "/treasury", icon: <BankOutlined />, label: "L3 银行·发票·费用" },
  { key: "/coffee", icon: <CoffeeOutlined />, label: "L4 咖啡进销存" },
  { key: "/projects", icon: <ProjectOutlined />, label: "L5 展会与外部对接" },
  { key: "/analytics", icon: <AuditOutlined />, label: "L6 经营分析" },
];

export function LayoutShell() {
  const location = useLocation();
  const navigate = useNavigate();

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: systemApi.getHealth,
    refetchInterval: 30_000,
  });

  const health = healthQuery.data;

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Sider width={232} theme="light" style={{ borderRight: "1px solid #f0f0f0" }}>
        <div
          style={{
            height: 56,
            display: "flex",
            alignItems: "center",
            gap: 8,
            padding: "0 16px",
            borderBottom: "1px solid #f0f0f0",
          }}
        >
          <AppstoreOutlined style={{ fontSize: 18, color: "#1677ff" }} />
          <Typography.Text strong style={{ fontSize: 15 }}>
            Work-OS 2.0
          </Typography.Text>
          <Tag color="blue" style={{ marginLeft: "auto", marginInlineEnd: 0 }}>
            S0
          </Tag>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[location.pathname]}
          items={NAV_ITEMS}
          onClick={({ key }) => navigate(key)}
          style={{ borderRight: 0, paddingTop: 8 }}
        />
      </Sider>
      <Layout>
        <Header
          style={{
            height: 56,
            lineHeight: "56px",
            background: "#fff",
            padding: "0 20px",
            borderBottom: "1px solid #f0f0f0",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
          }}
        >
          <Typography.Text type="secondary">
            Clean-room Rebuild · 六层单向依赖 · 干净空库起账
          </Typography.Text>
          <Space size="small">
            <Tag color={health?.db_ok ? "success" : "error"}>
              {health?.db_ok ? "PostgreSQL 已连接" : "数据库检查中"}
            </Tag>
            {health?.alembic_revision ? (
              <Tag color="geekblue">{health.alembic_revision}</Tag>
            ) : null}
            {health?.storage_backend ? (
              <Tag>{`存储: ${health.storage_backend}`}</Tag>
            ) : null}
            {health?.base_currency ? (
              <Tag color="gold">{`本位币: ${health.base_currency}`}</Tag>
            ) : null}
          </Space>
        </Header>
        <Content style={{ padding: 20, background: "#f5f7fa" }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}
