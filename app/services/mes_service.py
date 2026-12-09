"""
MES 料架报错服务
==================
提供料架红灯状态查询、清除，Pangu 错误查询、清除等功能。
使用 MySQL 连接池和 Oracle 瘦模式连接，支持线程安全。
"""
import asyncio
from typing import Optional
import mysql.connector
from mysql.connector import pooling
import oracledb
import requests
import json
import threading
from app.core.config import settings
from app.core.logging import logger
from app.schemas.exception import BusinessException, ErrorCode


# MySQL 连接池（懒加载）
_mysql_pool = None


def _get_mysql_pool():
    """获取 MySQL 连接池（单例懒加载）"""
    global _mysql_pool
    if _mysql_pool is None:
        _mysql_pool = pooling.MySQLConnectionPool(
            pool_name="mes_mysql_pool",
            pool_size=5,
            host=settings.MES_MYSQL_HOST,
            port=settings.MES_MYSQL_PORT,
            user=settings.MES_MYSQL_USER,
            password=settings.MES_MYSQL_PASSWORD,
            database=settings.MES_MYSQL_DATABASE,
        )
    return _mysql_pool


# Oracle 连接锁（瘦模式不支持多线程并发连接）
oracle_lock = threading.Lock()


class RackErrorItem:
    """红灯储位信息"""
    def __init__(self, loc_barcode: str, loc_status: str, lamp_red: str,
                 materiel_cd: Optional[str], materiel_barcode: Optional[str],
                 shelf_time: Optional[str], materiel_qty: int, vendor_cd: Optional[str],
                 text1: Optional[str], text2: Optional[str]):
        self.locBarcode = loc_barcode
        self.locStatus = loc_status
        self.lampRed = lamp_red
        self.materielCD = materiel_cd
        self.materielBarcode = materiel_barcode
        self.shelfTime = shelf_time
        self.materielQTY = materiel_qty
        self.vendorCD = vendor_cd
        self.text1 = text1
        self.text2 = text2


class PanguErrorItem:
    """Pangu 错误信息"""
    def __init__(self, error_id: str, message: str, rack_no: str, position_code: str):
        self.id = error_id
        self.message = message
        self.rack_no = rack_no
        self.position_code = position_code


class MesService:
    """MES 料架报错服务"""

    def _get_mysql_conn(self):
        """获取 MySQL 连接"""
        try:
            return _get_mysql_pool().get_connection()
        except Exception as e:
            logger.error(f"MySQL 连接失败: {str(e)}")
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message=f"数据库连接失败: {str(e)}",
            )

    def _get_oracle_conn(self):
        """获取 Oracle 连接（线程安全）"""
        try:
            with oracle_lock:
                dsn = f"{settings.MES_ORACLE_HOST}:{settings.MES_ORACLE_PORT}/{settings.MES_ORACLE_SERVICE_NAME}"
                return oracledb.connect(
                    user=settings.MES_ORACLE_USER,
                    password=settings.MES_ORACLE_PASSWORD,
                    dsn=dsn,
                )
        except Exception as e:
            logger.error(f"Oracle 连接失败: {str(e)}")
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message=f"数据库连接失败: {str(e)}",
            )

    async def get_rack_errors(self) -> list[dict]:
        """获取所有红灯状态的储位信息"""
        conn = None
        try:
            conn = self._get_mysql_conn()
            with conn.cursor(dictionary=True) as cursor:
                query = """
                    SELECT locBarcode, locStatus, lampRed, lampGreen, lampBlue,
                           materielCD, materielBarcode, shelfTime, materielQTY,
                           vendorCD, text1, text2
                    FROM basic_loc
                    WHERE lampRed = '1'
                """
                cursor.execute(query)
                results = cursor.fetchall()
                return results
        except Exception as e:
            logger.error(f"查询红灯储位失败: {str(e)}")
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message=f"查询红灯储位失败: {str(e)}",
            )
        finally:
            if conn:
                conn.close()

    async def clear_rack_error(self, loc_barcode: str, user_id: str = "system") -> bool:
        """清除指定储位的红灯状态"""
        conn = None
        try:
            conn = self._get_mysql_conn()
            with conn.cursor() as cursor:
                query = """
                    UPDATE basic_loc
                    SET locStatus = 'N', materielCD = NULL, materielBarcode = NULL,
                        materielDate = NULL, lampRed = 0, lampGreen = 0, lampBlue = 0,
                        oldstock = 0, newstock = 0, shelfTime = NULL, lampStatus = 'N',
                        lampSend = '3', materielQTY = 0, materielPici = NULL,
                        vendorCD = NULL, text1 = NULL, text2 = NULL, text3 = NULL,
                        text4 = NULL, lampNo = NULL, IsTailings = 0
                    WHERE locBarcode = %s
                """
                cursor.execute(query, (loc_barcode,))
                affected_rows = cursor.rowcount
                conn.commit()

                if affected_rows > 0:
                    await self._log_user_action(user_id, "CLEAR_RED_LAMP",
                                                f"清除储位红灯: {loc_barcode}", "mysql")
                    return True
                else:
                    return False
        except Exception as e:
            logger.error(f"清除红灯失败: {str(e)}")
            if conn:
                conn.rollback()
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message=f"清除红灯失败: {str(e)}",
            )
        finally:
            if conn:
                conn.close()

    async def get_pangu_errors(self, rack_no: str, db_type: str = "oracle") -> list[dict]:
        """获取 PanguCall 错误信息"""
        conn = None
        try:
            if db_type.lower() == "oracle":
                conn = self._get_oracle_conn()
                param_style = ":"
            else:
                conn = self._get_mysql_conn()
                param_style = "%s"

            with conn.cursor() as cursor:
                if db_type.lower() == "oracle":
                    query = """
                        SELECT ID as error_id, ERRORCONTENT AS error_content,
                               RACKNO AS rack_no, POSITIONCODE AS position_code
                        FROM TB_ERROR_RACK
                        WHERE TYPE = 1 AND STATUS = 1 AND RACKNO = :rack_no
                    """
                    params = {"rack_no": rack_no}
                else:
                    query = """
                        SELECT ID as error_id, ERRORCONTENT AS error_content,
                               RACKNO AS rack_no, POSITIONCODE AS position_code
                        FROM TB_ERROR_RACK
                        WHERE TYPE = 1 AND STATUS = 1 AND RACKNO = %s
                    """
                    params = (rack_no,)

                cursor.execute(query, params)
                columns = [col[0] for col in cursor.description]
                rows = cursor.fetchall()
                errors = [dict(zip(columns, row)) for row in rows]

                formatted_errors = []
                for error in errors:
                    formatted_errors.append({
                        "id": str(error["error_id"]),
                        "message": error["error_content"],
                        "rack_no": error["rack_no"],
                        "position_code": error["position_code"],
                    })

                return formatted_errors
        except Exception as e:
            logger.error(f"查询 Pangu 错误信息失败: {str(e)}")
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message=f"查询 Pangu 错误信息失败: {str(e)}",
            )
        finally:
            if conn:
                conn.close()

    async def clear_pangu_error(self, error_id: str, user_id: str, db_type: str = "oracle") -> bool:
        """清除 PanguCall 错误"""
        # 第一步：获取错误信息
        error_info = None
        conn = None
        try:
            if db_type.lower() == "oracle":
                conn = self._get_oracle_conn()
            else:
                conn = self._get_mysql_conn()

            with conn.cursor() as cursor:
                if db_type.lower() == "mysql":
                    cursor.execute("SELECT RACKNO, POSITIONCODE FROM TB_ERROR_RACK WHERE ID = %s", (error_id,))
                else:
                    cursor.execute("SELECT RACKNO, POSITIONCODE FROM TB_ERROR_RACK WHERE ID = :error_id",
                                   {"error_id": error_id})
                error_info = cursor.fetchone()
        except Exception as e:
            logger.error(f"查询错误详情失败: {str(e)}")
        finally:
            if conn:
                conn.close()

        if not error_info:
            raise BusinessException(
                code=ErrorCode.PARAM_ERROR,
                message="未找到指定错误记录",
            )

        rack_no, position_code = error_info

        # 第二步：调用 Pangu API
        payload = {
            "ID": rack_no,
            "PositionNo": position_code,
            "OPType": "109",
            "Status": "0",
        }

        try:
            logger.info(f"调用 Pangu API: {settings.PANGU_API_URL}, 参数: {json.dumps(payload)}")

            session = requests.Session()
            adapter = requests.adapters.HTTPAdapter(
                max_retries=3,
                pool_connections=10,
                pool_maxsize=10,
            )
            session.mount("http://", adapter)
            session.mount("https://", adapter)

            response = session.post(
                settings.PANGU_API_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=(3.0, 5.0),
            )

            response.raise_for_status()
            result = response.json()
            logger.info(f"Pangu API 响应: {json.dumps(result)}")

            if result.get("Status") != "0":
                error_msg = result.get("Error", "未知错误")
                logger.error(f"Pangu API 调用失败: {error_msg}")
                raise BusinessException(
                    code=ErrorCode.EXTERNAL_SERVICE_ERROR,
                    message=f"清除失败: {error_msg}",
                )

        except requests.exceptions.Timeout:
            logger.error("调用 Pangu API 超时")
            raise BusinessException(
                code=ErrorCode.EXTERNAL_SERVICE_ERROR,
                message="清除超时，请稍后重试",
            )
        except requests.exceptions.ConnectionError:
            logger.error("连接 Pangu API 失败")
            raise BusinessException(
                code=ErrorCode.EXTERNAL_SERVICE_ERROR,
                message="无法连接 Pangu 服务",
            )
        except BusinessException:
            raise
        except Exception as e:
            logger.error(f"调用 Pangu API 失败: {str(e)}")
            raise BusinessException(
                code=ErrorCode.EXTERNAL_SERVICE_ERROR,
                message=f"清除失败: {str(e)}",
            )

        # 第三步：删除错误记录
        conn = None
        try:
            if db_type.lower() == "oracle":
                conn = self._get_oracle_conn()
            else:
                conn = self._get_mysql_conn()

            with conn.cursor() as cursor:
                if db_type.lower() == "mysql":
                    cursor.execute("DELETE FROM TB_ERROR_RACK WHERE ID = %s", (error_id,))
                else:
                    cursor.execute("DELETE FROM TB_ERROR_RACK WHERE ID = :error_id", {"error_id": error_id})

                conn.commit()

                if cursor.rowcount > 0:
                    await self._log_user_action(user_id, "CLEAR_PANGU_ERROR",
                                                f"清除 Pangu 错误: ID={error_id}, 料架={rack_no}, 储位={position_code}",
                                                db_type)
                    return True
                else:
                    raise BusinessException(
                        code=ErrorCode.PARAM_ERROR,
                        message="错误记录已被删除",
                    )
        except BusinessException:
            raise
        except Exception as e:
            logger.error(f"删除错误记录失败: {str(e)}")
            if conn:
                conn.rollback()
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message=f"删除记录失败: {str(e)}",
            )
        finally:
            if conn:
                conn.close()

    async def log_user_action(self, user_id: str, action: str, details: str, db_type: str = "mysql") -> dict:
        """记录用户操作日志"""
        success = await self._log_user_action(user_id, action, details, db_type)
        if success:
            return {"message": "操作日志记录成功"}
        else:
            raise BusinessException(
                code=ErrorCode.DATABASE_ERROR,
                message="操作日志记录失败",
            )

    async def _log_user_action(self, user_id: str, action: str, details: str, db_type: str = "mysql") -> bool:
        """内部方法：记录用户操作到数据库"""
        conn = None
        try:
            if db_type.lower() == "mysql":
                conn = self._get_mysql_conn()
            else:
                conn = self._get_oracle_conn()

            with conn.cursor() as cursor:
                if db_type.lower() == "mysql":
                    query = """
                        INSERT INTO user_action_logs (user_id, action_type, action_details, action_time)
                        VALUES (%s, %s, %s, NOW())
                    """
                    params = (user_id, action, details)
                else:
                    query = """
                        INSERT INTO user_action_logs (log_id, user_id, action_type, action_details, action_time)
                        VALUES (action_log_seq.NEXTVAL, :user_id, :action, :details, SYSTIMESTAMP)
                    """
                    params = {
                        "user_id": user_id,
                        "action": action,
                        "details": details,
                    }

                cursor.execute(query, params)
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"用户操作日志记录失败: {str(e)}")
            if conn:
                conn.rollback()
            return False
        finally:
            if conn:
                conn.close()
