@echo off
chcp 65001 >nul
setlocal
rem 见微知著 · Neo4j 启动器
rem 用途：Windows 服务方式需要管理员权限（Start-Service 会报"无法打开服务"），
rem       这个脚本用普通用户权限直接拉起同一个库，端口与数据目录完全一致。
set NEO4J_HOME=D:\neo4j-community-2026.10.2
set JAVA_HOME=D:\neo4j-runtime25

if not exist "%JAVA_HOME%\bin\java.exe" (
  echo [错误] 找不到 Java 运行时：%JAVA_HOME%
  echo 请把完整 JRE 放到该目录，或修改本文件里的 JAVA_HOME。
  pause
  exit /b 1
)
if not exist "%NEO4J_HOME%\data\databases\neo4j" (
  echo [错误] 找不到数据库目录：%NEO4J_HOME%\data\databases\neo4j
  pause
  exit /b 1
)

echo ============================================
echo  见微知著 Neo4j
echo  数据目录：%NEO4J_HOME%\data\databases\neo4j
echo  浏览器：  http://localhost:7474
echo  Bolt：    bolt://127.0.0.1:7687
echo  关闭窗口即停止服务。
echo ============================================
echo.

cd /d %NEO4J_HOME%
"%JAVA_HOME%\bin\java.exe" -cp "lib\*" ^
  -Dlog4j2.configurationFile=%NEO4J_HOME%\conf\server-logs.xml ^
  org.neo4j.server.Neo4jCommunity ^
  --home-dir=%NEO4J_HOME% --config-dir=%NEO4J_HOME%\conf

echo.
echo Neo4j 已退出。
pause
