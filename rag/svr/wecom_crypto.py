#
#  Copyright 2024 The InfiniFlow Authors. All Rights Reserved.
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
#
"""
企业微信消息加解密工具类

参考企业微信官方加解密库实现
https://developer.work.weixin.qq.com/document/path/90307
"""

import base64
import hashlib
import random
import socket
import struct
import time
import xml.etree.ElementTree as ET
from typing import Tuple, Optional

try:
    from Crypto.Cipher import AES
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False


class WXBizMsgCryptError(Exception):
    """企业微信加解密异常"""

    # 错误码定义
    OK = 0
    VALIDATE_SIGNATURE_ERROR = -40001
    PARSE_XML_ERROR = -40002
    COMPUTE_SIGNATURE_ERROR = -40003
    ILLEGAL_AES_KEY = -40004
    VALIDATE_CORPID_ERROR = -40005
    ENCRYPT_AES_ERROR = -40006
    DECRYPT_AES_ERROR = -40007
    ILLEGAL_BUFFER = -40008
    ENCODE_BASE64_ERROR = -40009
    DECODE_BASE64_ERROR = -40010
    GEN_RETURN_XML_ERROR = -40011

    def __init__(self, code: int, message: str = ""):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")


class PKCS7Encoder:
    """PKCS7 填充/去除填充"""

    block_size = 32

    @classmethod
    def encode(cls, text: bytes) -> bytes:
        """对需要加密的明文进行填充补位"""
        text_length = len(text)
        amount_to_pad = cls.block_size - (text_length % cls.block_size)
        if amount_to_pad == 0:
            amount_to_pad = cls.block_size
        pad = chr(amount_to_pad).encode()
        return text + pad * amount_to_pad

    @classmethod
    def decode(cls, decrypted: bytes) -> bytes:
        """删除解密后明文的补位字符"""
        pad = decrypted[-1]
        if pad < 1 or pad > cls.block_size:
            pad = 0
        return decrypted[:-pad]


class WXBizMsgCrypt:
    """
    企业微信消息加解密类

    使用方法：
    1. 实例化：crypt = WXBizMsgCrypt(token, encoding_aes_key, corp_id)
    2. 解密消息：ret, xml_content = crypt.decrypt_msg(msg_signature, timestamp, nonce, xml_data)
    3. 加密消息：ret, encrypted_xml = crypt.encrypt_msg(reply_msg, nonce, timestamp)
    """

    def __init__(self, token: str, encoding_aes_key: str, corp_id: str):
        """
        初始化

        Args:
            token: 企业微信后台配置的 Token
            encoding_aes_key: 企业微信后台配置的 EncodingAESKey（43位）
            corp_id: 企业ID
        """
        if not CRYPTO_AVAILABLE:
            raise ImportError("pycryptodome is required for message encryption. "
                              "Install it with: pip install pycryptodome")

        self.token = token
        self.corp_id = corp_id

        try:
            self.key = base64.b64decode(encoding_aes_key + "=")
            assert len(self.key) == 32
        except Exception:
            raise WXBizMsgCryptError(
                WXBizMsgCryptError.ILLEGAL_AES_KEY,
                "Invalid EncodingAESKey"
            )

    def _get_random_str(self) -> str:
        """生成随机字符串"""
        chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
        return "".join(random.choice(chars) for _ in range(16))

    def _compute_signature(self, token: str, timestamp: str, nonce: str, encrypt: str) -> str:
        """计算签名"""
        try:
            params = [token, timestamp, nonce, encrypt]
            params.sort()
            sha1 = hashlib.sha1()
            sha1.update("".join(params).encode())
            return sha1.hexdigest()
        except Exception:
            raise WXBizMsgCryptError(
                WXBizMsgCryptError.COMPUTE_SIGNATURE_ERROR,
                "Signature computation failed"
            )

    def _encrypt(self, text: str) -> str:
        """AES加密"""
        try:
            # 16位随机字符串 + 网络字节序的消息长度(4字节) + 消息内容 + CorpID
            text_bytes = text.encode()
            random_str = self._get_random_str().encode()
            msg_len = struct.pack("I", socket.htonl(len(text_bytes)))

            content = random_str + msg_len + text_bytes + self.corp_id.encode()
            content = PKCS7Encoder.encode(content)

            cipher = AES.new(self.key, AES.MODE_CBC, self.key[:16])
            encrypted = cipher.encrypt(content)

            return base64.b64encode(encrypted).decode()
        except Exception as e:
            raise WXBizMsgCryptError(
                WXBizMsgCryptError.ENCRYPT_AES_ERROR,
                f"AES encryption failed: {e}"
            )

    def _decrypt(self, text: str) -> str:
        """AES解密"""
        try:
            cipher = AES.new(self.key, AES.MODE_CBC, self.key[:16])
            decrypted = cipher.decrypt(base64.b64decode(text))
            decrypted = PKCS7Encoder.decode(decrypted)

            # 去除随机字符串(16字节)，获取消息长度(4字节)
            msg_len = socket.ntohl(struct.unpack("I", decrypted[16:20])[0])
            content = decrypted[20:20 + msg_len].decode()
            from_corp_id = decrypted[20 + msg_len:].decode()

            if from_corp_id != self.corp_id:
                raise WXBizMsgCryptError(
                    WXBizMsgCryptError.VALIDATE_CORPID_ERROR,
                    f"CorpID mismatch: expected {self.corp_id}, got {from_corp_id}"
                )

            return content
        except WXBizMsgCryptError:
            raise
        except Exception as e:
            raise WXBizMsgCryptError(
                WXBizMsgCryptError.DECRYPT_AES_ERROR,
                f"AES decryption failed: {e}"
            )

    def _extract_from_xml(self, xml_text: str) -> Tuple[str, str]:
        """从XML中提取加密消息和待验证的ToUserName"""
        try:
            root = ET.fromstring(xml_text)
            encrypt = root.find("Encrypt").text
            to_user_name = root.find("ToUserName")
            to_user_name = to_user_name.text if to_user_name is not None else ""
            return encrypt, to_user_name
        except Exception as e:
            raise WXBizMsgCryptError(
                WXBizMsgCryptError.PARSE_XML_ERROR,
                f"XML parsing failed: {e}"
            )

    def _generate_xml(self, encrypt: str, signature: str, timestamp: str, nonce: str) -> str:
        """生成加密响应XML"""
        return f"""<xml>
<Encrypt><![CDATA[{encrypt}]]></Encrypt>
<MsgSignature><![CDATA[{signature}]]></MsgSignature>
<TimeStamp>{timestamp}</TimeStamp>
<Nonce><![CDATA[{nonce}]]></Nonce>
</xml>"""

    def verify_url(self, msg_signature: str, timestamp: str, nonce: str, echostr: str) -> Tuple[int, str]:
        """
        验证URL有效性

        Args:
            msg_signature: 签名串
            timestamp: 时间戳
            nonce: 随机串
            echostr: 随机加密字符串

        Returns:
            (错误码, 解密后的echostr)
        """
        try:
            signature = self._compute_signature(self.token, timestamp, nonce, echostr)
            if signature != msg_signature:
                return WXBizMsgCryptError.VALIDATE_SIGNATURE_ERROR, ""

            decrypted = self._decrypt(echostr)
            return WXBizMsgCryptError.OK, decrypted
        except WXBizMsgCryptError as e:
            return e.code, ""

    def decrypt_msg(self, msg_signature: str, timestamp: str, nonce: str,
                    xml_data: str) -> Tuple[int, str]:
        """
        解密消息

        Args:
            msg_signature: 签名串
            timestamp: 时间戳
            nonce: 随机串
            xml_data: 加密的XML消息体

        Returns:
            (错误码, 解密后的XML消息)
        """
        try:
            encrypt, to_user_name = self._extract_from_xml(xml_data)

            signature = self._compute_signature(self.token, timestamp, nonce, encrypt)
            if signature != msg_signature:
                return WXBizMsgCryptError.VALIDATE_SIGNATURE_ERROR, ""

            decrypted = self._decrypt(encrypt)
            return WXBizMsgCryptError.OK, decrypted
        except WXBizMsgCryptError as e:
            return e.code, ""

    def encrypt_msg(self, reply_msg: str, nonce: str,
                    timestamp: Optional[str] = None) -> Tuple[int, str]:
        """
        加密回复消息

        Args:
            reply_msg: 待回复的消息明文（XML格式）
            nonce: 随机串
            timestamp: 时间戳，如不提供则自动生成

        Returns:
            (错误码, 加密后的XML消息)
        """
        try:
            if timestamp is None:
                timestamp = str(int(time.time()))

            encrypt = self._encrypt(reply_msg)
            signature = self._compute_signature(self.token, timestamp, nonce, encrypt)
            encrypted_xml = self._generate_xml(encrypt, signature, timestamp, nonce)

            return WXBizMsgCryptError.OK, encrypted_xml
        except WXBizMsgCryptError as e:
            return e.code, ""


def create_reply_xml(from_user: str, to_user: str, content: str,
                     msg_type: str = "text") -> str:
    """
    创建回复消息的XML

    Args:
        from_user: 发送者（企业应用）
        to_user: 接收者（用户）
        content: 消息内容
        msg_type: 消息类型

    Returns:
        XML格式的消息
    """
    timestamp = int(time.time())

    if msg_type == "text":
        return f"""<xml>
<ToUserName><![CDATA[{to_user}]]></ToUserName>
<FromUserName><![CDATA[{from_user}]]></FromUserName>
<CreateTime>{timestamp}</CreateTime>
<MsgType><![CDATA[text]]></MsgType>
<Content><![CDATA[{content}]]></Content>
</xml>"""
    else:
        raise ValueError(f"Unsupported message type: {msg_type}")
