# 自建云端数据库备份

使用现有 GitHub Actions 云端运行器，每天北京时间 03:00 备份指定 Supabase 项目的 public schema。无需本机在线。GitHub 定时任务可能延迟。

备份通过只读 PostgreSQL 连接执行 pg_dump，检查归档目录，使用 age 公钥加密，上传至现有 R2 的 database-backups/ 前缀。回读校验 SHA-256 后写入完成清单。失败时工作流报错，不写完成清单。

## 启用前

1. 在安全位置生成并独立保存 age 私钥。私钥不能提交到 Git 或存放在备份桶内。
2. 在 GitHub production 环境变量 BACKUP_AGE_RECIPIENT 中设置对应 age 公钥。现有数据库及 R2 环境凭证由工作流读取。
3. 将工作流合并至默认分支后，手动运行一次并核查 R2 清单。定时任务仅在默认分支启用。
4. 使用私钥解密，在隔离的 PostgreSQL 实例验证恢复。归档目录检查不等于恢复演练。

## 范围与限制

仅备份应用 public schema，不包含 Supabase 托管的 auth/storage 等 schema、平台配置或 R2 原件。R2 备份与原件位于同一桶，桶级故障可能同时影响两者。独立副本和保留策略需另行配置。脚本不删除任何旧备份。
