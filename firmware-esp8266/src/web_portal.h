#pragma once
#include <Arduino.h>
#include <WiFiClient.h>

// ESP8266 Web 配网门户（AP 模式监听 :80；STA 模式复用 :3240 提供轻量管理/重配网页）
void webPortalInit();    // 注册路由（不监听端口）
void webPortalStart();   // 开始监听 :80
void webPortalStop();    // 停止监听并释放 lwIP 监听 PCB
void webPortalLoop();    // 轮询 HTTP 客户端
void webPortalHandleStaHttp(WiFiClient& client, uint8_t* buf, size_t initialLen, size_t bufCap);