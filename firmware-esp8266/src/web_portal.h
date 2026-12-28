#pragma once
#include <Arduino.h>

// ESP8266 Web 配网门户（仅 AP 配网模式运行，见 main.cpp 的状态切换）
void webPortalInit();    // 注册路由（不监听端口）
void webPortalStart();   // 开始监听 :80
void webPortalStop();    // 停止监听并释放 lwIP 监听 PCB
void webPortalLoop();    // 轮询 HTTP 客户端