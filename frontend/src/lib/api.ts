/**
 * Axios API client with authentication interceptors.
 */
import axios from 'axios'

const apiClient = axios.create({
  baseURL: process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000',
  headers: {
    'Content-Type': 'application/json',
  },
})

// Request interceptor: inject auth token
apiClient.interceptors.request.use(
  (config) => {
    if (typeof window !== 'undefined') {
      const token = localStorage.getItem('access_token')
      if (token) {
        config.headers.Authorization = `Bearer ${token}`
      }
    }
    return config
  },
  (error) => Promise.reject(error)
)

// An admin can limit the screens to one faculty or staff account
apiClient.interceptors.request.use((config) => {
  const viewUser = typeof window !== 'undefined' ? localStorage.getItem('view_user') : null
  if (viewUser) config.headers['X-View-User'] = viewUser
  return config
})

// Refresh tokens rotate, so parallel 401s must share a single refresh
let refreshing: Promise<string> | null = null

function refreshAccessToken(refreshToken: string): Promise<string> {
  refreshing ??= axios
    .post(
      `${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000'}/api/auth/refresh`,
      { refresh_token: refreshToken }
    )
    .then(({ data }) => {
      localStorage.setItem('access_token', data.access_token)
      if (data.refresh_token) {
        localStorage.setItem('refresh_token', data.refresh_token)
      }
      return data.access_token as string
    })
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

// Response interceptor: handle 401 with token refresh
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config

    // If 401 and not already retried, attempt refresh
    // A failed login is a 401 too: let the login page show the error
    const isLogin = originalRequest?.url?.includes('/api/auth/login')
    if (error.response?.status === 401 && !originalRequest._retry && !isLogin) {
      originalRequest._retry = true

      try {
        const refreshToken = localStorage.getItem('refresh_token')
        if (!refreshToken) {
          // No refresh token, redirect to login
          if (typeof window !== 'undefined') {
            localStorage.removeItem('access_token')
            localStorage.removeItem('refresh_token')
            window.location.href = '/login'
          }
          return Promise.reject(error)
        }

        const access_token = await refreshAccessToken(refreshToken)

        // Retry original request with new token
        originalRequest.headers.Authorization = `Bearer ${access_token}`
        return apiClient(originalRequest)
      } catch (refreshError) {
        // Refresh failed, clear tokens and redirect
        if (typeof window !== 'undefined') {
          localStorage.removeItem('access_token')
          localStorage.removeItem('refresh_token')
          window.location.href = '/login'
        }
        return Promise.reject(refreshError)
      }
    }

    return Promise.reject(error)
  }
)

export default apiClient
