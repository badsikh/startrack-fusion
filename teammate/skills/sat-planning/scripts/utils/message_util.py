import socket

# import struct

# def message_recive(client_socket):
#     try:
#         # 接收长度编码
#         length_bytes = client_socket.recv(4)
#         if not length_bytes:
#             raise ConnectionResetError("Connection closed by the remote host")

#         # 解包长度编码
#         length = struct.unpack('!I', length_bytes)[0]

#         # 根据长度接收消息
#         response = b''
#         while len(response) < length:
#             remaining = length - len(response)
#             chunk = client_socket.recv(min(4096, remaining))
#             if not chunk:
#                 raise ConnectionResetError("Connection closed by the remote host")
#             response += chunk

#         # 解码消息
#         message = response.decode()
#         # print(message)
#         return message
#     except (ConnectionResetError, socket.error) as e:
#         print(f"Error receiving message: {e}")
#         return None


# def message_send(client_socket, response):
#     try:
#         # print(response)
#         response_encode = response.encode()
#         length = len(response_encode)
#         # 打包长度编码
#         length_bytes = struct.pack('!I', length)
#         # 发送长度编码
#         client_socket.sendall(length_bytes)
#         # 发送消息内容
#         client_socket.sendall(response_encode)
#     except (ConnectionResetError, socket.error) as e:
#         print(f"Error sending message: {e}")

def satellite_id2port(satellite_id,env='real'):
    if env == 'real':
        base_port = 5000
    elif env == 'simulation':
        base_port = 4000
    if satellite_id == 'SatelliteLinks_simulation':
        port = base_port
    elif satellite_id == 'SatelliteLinks_planning':
        port = base_port+100
    else:
        port_id = int(satellite_id.split('-')[-1])
        port = base_port + port_id
    return port

def send_command_via_tcp(command, satellite_id, env='real',ip='127.0.0.1'):
    """
    通过 TCP/IP 协议发送命令到指定地址。
    :param command: 要发送的命令字符串
    :param ip: 目标 IP 地址，默认为 127.0.0.1
    :param port: 目标端口，默认为 5005
    """
    port = satellite_id2port(satellite_id,env)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client_socket:
            client_socket.connect((ip, port))
            message_send(client_socket,command)
            client_socket.close()
            # print(f"Command sent: {command}")
    except Exception as e:
        print(f"Failed to send command: {e},port: {port}")

def message_recive(client_socket):
    response = client_socket.recv(665536)
    # 解码消息
    message = response.decode()
    return message

def message_send(client_socket,response):
    response_encode = response.encode()
    client_socket.sendall(response_encode)
