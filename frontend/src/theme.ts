import type { ThemeConfig } from 'antd'

export const lightTheme: ThemeConfig = {
  token: {
    colorPrimary: '#1668dc',
    colorInfo: '#1668dc',
    borderRadius: 6,
    fontSize: 14,
  },
  components: {
    Layout: {
      headerBg: '#ffffff',
      siderBg: '#001529',
      bodyBg: '#f5f6f8',
    },
  },
}

export const darkTheme: ThemeConfig = {
  token: {
    colorPrimary: '#3b82f6',
    colorInfo: '#3b82f6',
    borderRadius: 6,
    fontSize: 14,
    colorBgBase: '#141414',
  },
  components: {
    Layout: {
      headerBg: '#1f1f1f',
      siderBg: '#0d1117',
      bodyBg: '#141414',
    },
  },
}
