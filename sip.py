"""
Wrapper module để ánh xạ tên package 'sip' (phiên bản cũ) tới PyQt5.sip.
PyInstaller đôi khi kỳ vọng tồn tại module 'sip', nên file này giúp
đảm bảo quá trình đóng gói hoạt động ổn định mà không ảnh hưởng logic chương trình.
"""

from PyQt5.sip import *

