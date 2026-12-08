import { AppstoreOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Layout, Menu, Space, Tag, Typography } from "antd";
import type { MenuProps } from "antd";
import { Outlet, useLocation, useNavigate } from "react-router-dom";

import { findActiveNavGroup, NAV_GROUPS } from "@/app/navigation";
import { systemApi } from "@/shared/api/client";

const { Header, Sider, Content } = Layout;

export function LayoutShell() {
  const location = useLocation();
  const navigate = useNavigate();

  const activeGroup = findActiveNavGroup(location.pathname);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: systemApi.getHealth,
    refetchInterval: 30_000,
  });

  const health = healthQuery.data;

  const topMenuItems: MenuProps["items"] = NAV_GROUPS.map((group) => ({
    key: group.key,
    icon: group.icon,
    label: group.label,
  }));

  const sideMenuItems: MenuProps["items"] = activeGroup.sections.map((section, idx) => {
    const children = section.items.map((item) => ({
      key: item.path,
      icon: item.icon,
      label: item.label,
    }));
    if (section.groupLabel) {
      return {
        key: `${activeGroup.key}-sec-${idx}`,
        type: "group" as const,
        label: section.groupLabel,
        children,
      };
    }
    return children;
  }).flat();

  return (
    <Layout style={{ minHeight: "100vh" }}>
      <Header
        style={{
          height: 56,
          lineHeight: "56px",
          background: "#fff",
          padding: "0 20px",
          borderBottom: "1px solid #f0f0f0",
          display: "flex",
          alignItems: "center",
          gap: 16,
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            flexShrink: 0,
            cursor: "pointer",
          }}
          onClick={() => navigate("/")}
        >
          <AppstoreOutlined style={{ fontSize: 18, color: "#1677ff" }} />
          <Typography.Text strong style={{ fontSize: 15, whiteSpace: "nowrap" }}>
            Work-OS 2.0
          </Typography.Text>
          <Tag color="blue" style={{ marginInlineEnd: 0 }}>
            S0
          </Tag>
        </div>

        <Menu
          mode="horizontal"
          selectedKeys={[activeGroup.key]}
          items={topMenuItems}
          onClick={({ key }) => {
            const target = NAV_GROUPS.find((g) => g.key === key);
            if (target) {
              navigate(target.defaultPath);
            }
          }}
          style={{
            flex: 1,
            minWidth: 0,
            borderBottom: 0,
            lineHeight: "54px",
          }}
        />

        <Space size={6} style={{ flexShrink: 0 }}>
          <Tag color={health?.db_ok ? "success" : "error"} style={{ marginInlineEnd: 0 }}>
            {health?.db_ok ? "PostgreSQL 已连接" : "检查中"}
          </Tag>
          {health?.alembic_revision ? (
            <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>
              {health.alembic_revision}
            </Tag>
          ) : null}
          {health?.base_currency ? (
            <Tag color="gold" style={{ marginInlineEnd: 0 }}>
              {health.base_currency}
            </Tag>
          ) : null}
        </Space>
      </Header>

      <Layout>
        <Sider
          width={224}
          theme="light"
          style={{ borderRight: "1px solid #f0f0f0" }}
        >
          <div
            style={{
              padding: "12px 16px 8px",
              borderBottom: "1px solid #f5f5f5",
              display: "flex",
              alignItems: "center",
              gap: 8,
            }}
          >
            {activeGroup.icon}
            <Typography.Text strong>{activeGroup.label}</Typography.Text>
          </div>
          <Menu
            mode="inline"
            selectedKeys={[location.pathname]}
            items={sideMenuItems}
            onClick={({ key }) => navigate(key)}
            style={{ borderRight: 0, paddingTop: 4 }}
          />
        </Sider>

        <Content style={{ padding: 20, background: "#f5f7fa" }}>
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  );
}
