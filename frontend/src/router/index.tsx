import { lazy, Suspense } from 'react';
import { Navigate, createBrowserRouter } from 'react-router-dom';

import { useAuth } from '../contexts/AuthContext';
import { useTranslation } from 'react-i18next';
import { MainLayout } from '../layouts/MainLayout';
const CalendarPage = lazy(() => import('../pages/CalendarPage').then((module) => ({ default: module.CalendarPage })));
const CustomerPage = lazy(() => import('../pages/CustomerPage').then((module) => ({ default: module.CustomerPage })));
const DashboardPage = lazy(() => import('../pages/DashboardPage').then((module) => ({ default: module.DashboardPage })));
const EmployeePage = lazy(() => import('../pages/EmployeePage').then((module) => ({ default: module.EmployeePage })));
const HelpPage = lazy(() => import('../pages/HelpPage').then((module) => ({ default: module.HelpPage })));
const InventoryListPage = lazy(() => import('../pages/InventoryListPage').then((module) => ({ default: module.InventoryListPage })));
const LoginPage = lazy(() => import('../pages/LoginPage').then((module) => ({ default: module.LoginPage })));
const OrderListPage = lazy(() => import('../pages/OrderListPage').then((module) => ({ default: module.OrderListPage })));
const ProductPage = lazy(() => import('../pages/ProductPage').then((module) => ({ default: module.ProductPage })));
const RepairDashboard = lazy(() => import('../pages/RepairDashboard').then((module) => ({ default: module.RepairDashboard })));
const SalesPage = lazy(() => import('../pages/SalesPage').then((module) => ({ default: module.SalesPage })));
const SettingsPage = lazy(() => import('../pages/SettingsPage').then((module) => ({ default: module.SettingsPage })));
const StorePage = lazy(() => import('../pages/StorePage').then((module) => ({ default: module.StorePage })));

function LoadingPage(): JSX.Element {
  const { t } = useTranslation();
  return <div role="status" className="p-6 text-slate-500">{t('common.loading', 'Loading…')}</div>;
}

function RequireAuth({ children }: { children: JSX.Element }): JSX.Element {
  const { isAuthenticated } = useAuth();
  return isAuthenticated ? children : <Navigate to="/login" replace />;
}

function RequireAdmin({ children }: { children: JSX.Element }): JSX.Element {
  const { employee } = useAuth();
  return employee?.role === 'ADMIN' ? children : <Navigate to="/dashboard" replace />;
}

export const router = createBrowserRouter([
  {
    path: '/login',
    element: <Suspense fallback={<LoadingPage />}><LoginPage /></Suspense>,
  },
  {
    path: '/',
    element: (
      <RequireAuth>
        <MainLayout />
      </RequireAuth>
    ),
    children: [
      {
        index: true,
        element: <Navigate to="/dashboard" replace />,
      },
      {
        path: 'dashboard',
        element: <DashboardPage />,
      },
      {
        path: 'customers',
        element: <CustomerPage />,
      },
      {
        path: 'repairs',
        element: <RepairDashboard />,
      },
      {
        path: 'calendar',
        element: <CalendarPage />,
      },
      {
        path: 'sales',
        element: <SalesPage />,
      },
      {
        path: 'orders',
        element: <OrderListPage />,
      },
      {
        path: 'inventory',
        element: <InventoryListPage />,
      },
      {
        path: 'transfer',
        element: <Navigate to="/inventory" replace />,
      },
      {
        path: 'products',
        element: (
          <RequireAdmin>
            <ProductPage />
          </RequireAdmin>
        ),
      },
      {
        path: 'stores',
        element: (
          <RequireAdmin>
            <StorePage />
          </RequireAdmin>
        ),
      },
      {
        path: 'employees',
        element: (
          <RequireAdmin>
            <EmployeePage />
          </RequireAdmin>
        ),
      },
      {
        path: 'settings',
        element: <SettingsPage />,
      },
      {
        path: 'help',
        element: <HelpPage />,
      },
    ],
  },
]);
